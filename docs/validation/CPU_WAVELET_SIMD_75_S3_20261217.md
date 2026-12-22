# #75 S3 — Streifen-/Kachelgeometrie der 4K-Roh-Stages (cache-line-ausgerichtet)

Datum: 2026-12-17. Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run.
Slice: nur **S3** aus dem Slice-Plan vom 2026-12-13 auf
[#75](https://github.com/louis-0hrs/HyperCine/issues/75). Gestapelt auf dem
unveraenderten Draft [#615](https://github.com/louis-0hrs/HyperCine/pull/615)
(S2). Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, kein Merge, kein
Ready-Flip, kein Release.

> **Nachtrag 2026-12-22 — Alignment-Befund (#62): Zahlen alignment-unverified.**
> Die in diesem Receipt dokumentierten S3-Zeiten und Streifen-Tabellen wurden
> mit dem Produktions-Allocator `AlignedVector<int16_t>` (32-Byte-Alignment)
> gemessen. Der Guard von 32 `int16`-Samples (64 Bytes) erhaelt die
> Zeiger-Residue mod 64; `StripBoundaries` pruefte relative Offsets
> (`(b*stride) % 32 == 0`), nicht die tatsaechlichen Adressen von `src`, `low`
> und `high`. Die behauptete 64-Byte-Cache-Line-Trennung war daher nicht
> garantiert. **Alle Zeit- und Streifen-Tabellen in diesem Dokument sind
> alignment-unverified** und duerfen nicht als 64-Byte-cache-line-separiert
> gelesen werden. Der Benchmark enthaelt jetzt einen benchmark-only
> 64-Byte-Allocator fuer `src`/`low`/`high` (Produktions-`AlignedVector`
> unveraendert) und prueft an jedem Strip- und Guard-Start die echte Adresse
> modulo 64; Fix-Commit `6dffbcea6d25860d2ae7c370c550a20f2a5210ad` (Tree
> `10637f74c03b74b882e25f31f956108664216878`) aendert nur
> `benchmarks/benchmark_wavelet_simd.cpp`. Eine Neumessung der S3-Tabelle
> wurde nicht durchgefuehrt (geteilter Linux-VM-Host, nicht ruhig und anderer
> Host als das Windows-Receipt). Keine Multithread-Aussage ohne ausgerichtete
> Worker-Splits; die S4-Worker-Zahlen in #654 sind ebenfalls
> alignment-unverified und werden dort nur als Folge genannt, nicht in diesem
> Dokument editiert. Details und Exit-Codes: PR-Kommentar vom 2026-12-22.

## Identitaeten und Umfang

- Basis: S2-Head `d5e016c4a859747b3da2b53f2361c9db4024acd4`,
  Tree `0387c231ab4bca8f13c2eafc16f194d499c03d40` (Draft #615, Branch
  `measure/issue75-s2-session-stages-20261216`); S1-Head zur
  Stack-Basis `215e928255bbc5f2fdc367257f2dd5169825f011`
  (Draft #613, Branch `measure/issue75-s1-benchmark-pool-20261216`).
- Aktuelles `origin/main` bei der Messung: `efa088e79831b662533ead6ebaa70a40022634a4`,
  Tree `3a61b6a2b4414f4c928a0b2ecacd599ee6928b7c`.
- S3-Branch: `measure/issue75-s3-4k-strips-20261217`.
- S3-Code-Commit: `1f8418004b1d8b0757ca0ae79c2affea6bab4f3d`,
  Tree `aebb4e6021bffa90e021bd11840fbd6f82fb0af4`; Parent
  `d5e016c4a859747b3da2b53f2361c9db4024acd4`.
- Geaenderte Datei (nur eine, keine Produktionsdatei):
  - `benchmarks/benchmark_wavelet_simd.cpp` — Blob `7c34c2014b364a4b76659dfbda7d177f2610fbe4`,
    SHA-256 `87113a3077fca58963e8063791164e23a24d35039369fe5756e9a0fd1f775024`
    (22693 Bytes, LF-Blob-Inhalt), 523 Zeilen; Diff `d5e016c..1f84180`:
    +199/−22.
- `git diff d5e016c..1f84180 -- src include upstream` ist leer (0 Bytes);
  `git diff origin/main..1f84180 -- upstream/` ist leer (0 Bytes). Keine
  Aenderung an Codec, oeffentlichem Header, CMake/CTest, Workflow, Corpus oder
  `upstream/`.

## Umsetzung (nur `benchmarks/benchmark_wavelet_simd.cpp`)

- **Streifenplan:** `StripBoundaries(extent, strips, vertical, stride, output_stride)`
  schneidet die Stage entlang der Zeilen (horizontal) oder Spalten (vertikal).
  Die relative Grenze wird auf eine 64-Byte-Cache-Line ausgerichtet: vertikal sind das
  32 `int16`-Samples, horizontal gilt `(b*stride) % 32 == 0` und
  `(b*output_stride) % 32 == 0` (Quelle und Low/High-Ebenen). Nicht
  ausgerichtete oder das Extent nicht teilende Grenzen brechen mit
  `strip boundary is not cache-line aligned` ab. Fuer 4K/1080p mit 1/2/4
  Streifen sind alle relativen Grenzen exakt ausgerichtet; die tatsaechlichen
  Adressen waren auf diesem Stand nicht geprueft (alignment-unverified,
  siehe Nachtrag und Fix-Commit `6dffbcea`).
- **API unveraendert:** Jeder Streifen ruft die bestehende
  `ForwardHorizontal26`- bzw. `ForwardVertical26`-API auf den vorhandenen
  Puffern auf; die Low/High-Materialisierung (volle Ebenen, 4 Bytes/Pixel
  zusammen ≈ 31,6 MiB bei 4K) bleibt wie in S1/S2. Nur die Aufteilung und
  Reihenfolge der Aufrufe variiert. `src/cpu/wavelet_simd.cpp`,
  `src/cpu/wavelet_cpu.cpp` und alle anderen Quelldateien bleiben unberuehrt.
- **Arbeits-Set je Streifen:** `strip_working_set_bytes` = maximales
  Quell- plus Low/High-Set eines Streifens (4 Bytes/Pixel des Streifens);
  `plane_working_set_bytes` = volles Set (4 × Breite × Hoehe).
- **Identitaets- und Canary-Waechter:** Um `src`, `low` und `high` liegt je ein
  Guard von 32 Samples (64 Bytes), der aktive Puffer ist mit `12345` gefuellt.
  Nach jeder Phase (Referenz, 3 Warmups, getimte Laeufe) wird geprueft, dass
  Prefix/Suffix und der nicht geschriebene Teil der aktiven Ebene unveraendert
  `12345` sind (`stage canary changed ...`). Die Quelle wird je Aufruf
  samplegenau gegen eine Kopie verglichen (`wavelet stage modified its source
  plane`). Der volle Low/High-Ausgabebereich wird als FNV-1a-64 gehasht und
  gegen die 1-Streifen-Referenz derselben ISA und Geometrie verglichen
  (`strip result differs from the single-strip reference`). Die Referenz
  laeuft ausserhalb aller Zeitfenster; der Warmup- und End-Hash werden
  ausserhalb der Uhr gelesen.
- **CLI und JSON:** `benchmark_wavelet_simd <workers> [strips]`, Default
  `strips=1`; `strips` 1..8. Jede Stage-Zeile behaelt alle S1/S2-Felder und
  ergaenzt `strips`, `strip_boundaries`, `plane_working_set_bytes`,
  `strip_working_set_bytes`, `strip_output_hash`, `strip_reference_match:1`
  und `strip_canaries_intact:1`. Die Session-Zeile
  (`test_injected_fs3_session`) bleibt ohne Streifenfelder unveraendert.

## Build und fokussierte Tests

Host: Windows 11 x86_64 Gast (VM), AMD EPYC 7601 (16 logische Threads,
AVX2 vorhanden, AVX-512 nicht vorhanden), MSVC 19.44.35229.0, CMake 3.31.12,
Ninja 1.13.2, Python 3.12.10. Konfiguration: Ninja Release, Standalone ON,
Upstream OFF, Tests ON, Benchmarks ON, CUDA/Metal/Vulkan OFF,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`.

```sh
cmake -S . -B <build> -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_EXPORT_COMPILE_COMMANDS=ON \
  -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_STANDALONE=ON \
  -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=ON \
  -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF \
  -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON
cmake --build <build> --parallel 8
```

Fokussierte Tests auf dem gemessenen Quellstand (identisch mit Code-Commit
`1f84180`), vor dem Gate-Lauf:

```sh
ctest --test-dir <build> -C Release -R '^wavelet_simd' --output-on-failure
```

Ergebnis: **2/2 PASS**, Exit 0 — `wavelet_simd_exact` 19.11 s,
`wavelet_simd_packets` 7.87 s. Der eingefrorene erste Frame
`tests/fixtures/macos-filmscan3/flat.cfhd` und die 16 geordneten
AVX2-Frames gegen Scalar bleiben unveraendert.

## Messung: 4K-Streifen (`workers=1`)

Host wie oben; Seed `0x1337BEEF`, 3 Warmups, 31 getimte Frames,
`workers=1`, Clocks/Power OS-verwaltet, Affinity ungepinnt. Je
Streifenzahl zwei komplette sequenzielle Laeufe. Rohlogs bleiben lokal
ausserhalb von Git.

```sh
benchmark_wavelet_simd 1 1
benchmark_wavelet_simd 1 2
benchmark_wavelet_simd 1 4
```

### Arbeits-Set und Grenzen (3840×2160)

| Streifen | `strip_boundaries` horizontal (Zeilen) | `strip_boundaries` vertikal (Spalten) | Arbeits-Set je Streifen | Bytes |
| --- | --- | --- | --- | --- |
| 1 | `[0,2160]` | `[0,3840]` | volle Ebene | 33,177,600 (31.64 MiB) |
| 2 | `[0,1080,2160]` | `[0,1920,3840]` | halbe Ebene | 16,588,800 (15.82 MiB) |
| 4 | `[0,540,1080,1620,2160]` | `[0,960,1920,2880,3840]` | Viertelebene | 8,294,400 (7.91 MiB) |

`plane_working_set_bytes` ist 33,177,600 in allen Zeilen. Das Zeileninkrement
der 4K-Quelle betraegt 7680 Bytes, das der Low/High-Ebene 3840 Bytes; die
vertikalen Grenzen liegen bei 1920/3840/5760 Bytes (Spalten 960/1920/2880).
Alle vier horizontalen und vertikalen Grenzen (4 Streifen) sowie die
2-Streifen-Grenzen liegen auf 64-Byte-Grenzen.

### Stage-Median (ms), beide Laeufe und Mittel der Laufmediane

| ISA | Stage | Streifen | Lauf 1 | Lauf 2 | Mittel | Delta gegen Streife 1 |
| --- | --- | --- | --- | --- | --- | --- |
| 1 Scalar | horizontal | 1 | 47.090 | 52.742 | 49.916 | — |
| 1 Scalar | horizontal | 2 | 49.973 | 44.459 | 47.216 | −5.4 % |
| 1 Scalar | horizontal | 4 | 54.271 | 46.154 | 50.213 | +0.6 % |
| 1 Scalar | vertical | 1 | 70.047 | 74.123 | 72.085 | — |
| 1 Scalar | vertical | 2 | 74.498 | 69.795 | 72.146 | +0.1 % |
| 1 Scalar | vertical | 4 | 76.208 | 73.978 | 75.093 | +4.2 % |
| 2 AVX2 | horizontal | 1 | 4.084 | 3.799 | 3.941 | — |
| 2 AVX2 | horizontal | 2 | 4.345 | 3.701 | 4.023 | +2.1 % |
| 2 AVX2 | horizontal | 4 | 3.412 | 3.787 | 3.599 | −8.7 % |
| 2 AVX2 | vertical | 1 | 4.505 | 4.307 | 4.406 | — |
| 2 AVX2 | vertical | 2 | 5.613 | 5.503 | 5.558 | +26.1 % |
| 2 AVX2 | vertical | 4 | 5.983 | 7.000 | 6.492 | +47.3 % |

### Einordnung

- **Kein Streifengewinn:** Das Verkleinern des beruehrten Arbeits-Sets von
  31.64 MiB auf 15.82 MiB (2 Streifen) bzw. 7.91 MiB (4 Streifen) senkt die
  4K-Stage-Zeit nicht. Der einzige konsistente Effekt ist eine Verlangsamung:
  AVX2 vertikal steigt in beiden Laeufen von 4.31–4.51 ms auf 5.50–5.61 ms
  (2 Streifen) und 5.98–7.00 ms (4 Streifen); Scalar vertikal mit 4 Streifen
  auf 73.98–76.21 ms. Die uebrigen Deltas (Scalar horizontal −5.4 % bei 2
  Streifen, AVX2 horizontal −8.7 % bei 4 Streifen) liegen innerhalb der
  Lauf-zu-Lauf-Streuung dieses VM-Hosts (z. B. Scalar horizontal Streife 1:
  47.09 vs. 52.74 ms) und kehren sich im zweiten Lauf nicht konsistent um.
- **Die Materialisierung der vollen Low/High-Ebenen und die
  Streifengrenzen erklaeren die 4K-Zeit bei `workers=1` nicht.** Ein
  kleineres Arbeits-Set je Aufruf bringt keinen Durchsatzgewinn; die
  zusaetzlichen Aufrufe pro Frame kosten bei AVX2 vertikal messbar Zeit.
  Damit ist die Streifen-/Kachelhypothese fuer den Einzel-Worker-Fall
  **widerlegt**, nicht bestaetigt.
- **Der 8.0×-Deckel ist hier nicht gemessen:** Die 12-13-Linux-Baseline
  nannte 8.0× als Worker-Skalierung bei 48 Arbeitern (4K vertikal
  57,374 → 7,181 ms; 1080p horizontal nur 3.6× bei 24). Dieser Slice misst
  laut Plan `workers=1`; eine Worker-Skalierung mit Streifen (workers
  12/24/48) ist `NOT_RUN` und bleibt ausserhalb dieses Slices. Die
  Einzel-Worker-Zeiten skalieren mit der Pixelzahl: 1080p → 4K ist 4×
  Pixel, Scalar horizontal 12.09 → 49.92 ms (4.1×), Scalar vertikal
  17.64 → 72.09 ms (4.1×), AVX2 horizontal 0.90 → 3.94 ms (4.4×), AVX2
  vertikal 1.10 → 4.41 ms (4.0×).
- **Abbruchkriterium „1-Streifen-Median langsamer als Baseline“ nicht
  ausgeloest:** Ein unveraenderter S2-Baseline-Bau (`d5e016c`, ohne
  Streifenfelder) wurde auf demselben Host direkt vor den S3-Laeufen
  ausgefuehrt: 4K horizontal Scalar 52.184 ms, vertikal 77.606 ms, AVX2
  horizontal 4.018 ms, vertikal 4.605 ms. Die S3-Streife-1-Mittel
  (49.916 / 72.085 / 3.941 / 4.406 ms) sind nicht langsamer und liegen im
  selben VM-Streuband. Der 12-13-Linux-Wert (46,559 / 57,374 ms) wird
  nicht als eigene Messung uebernommen.

### 1080p-Stage-Median (ms), Mittel der beiden Laeufe

| ISA | Stage | Streifen 1 | Streifen 2 | Streifen 4 |
| --- | --- | --- | --- | --- |
| 1 Scalar | horizontal | 12.085 | 12.835 | 11.743 |
| 1 Scalar | vertical | 17.640 | 17.705 | 17.316 |
| 2 AVX2 | horizontal | 0.896 | 0.870 | 0.838 |
| 2 AVX2 | vertical | 1.096 | 1.090 | 1.163 |

Die 1080p-Zeilen zeigen dieselbe VM-Streuung und keinen systematischen
Streifengewinn; die Grenzen sind `[0,1080]` / `[0,540,1080]` /
`[0,270,540,810,1080]` (horizontal) und `[0,1920]` / `[0,960,1920]` /
`[0,480,960,1440,1920]` (vertikal), Arbeits-Set 8,294,400 / 4,147,200 /
2,073,600 Bytes.

## Identitaet: Koeffizienten, Hashes, Canaries, Session

- **FNV-64-Ausgabehashes (Low+High, aktive Region):**
  - 4K horizontal `49090cba5c36a7f4`; 4K vertikal `929944c2751b3c4a`;
  - 1080p horizontal `b08f898ce432e154`; 1080p vertikal `9ec2005f5ab44343`.
  Jeder Hash ist identisch ueber Streifen 1/2/4, ISA 1/2 (Scalar/AVX2) und
  beide Laeufe und stimmt mit der 1-Streifen-Referenz desselben Aufrufs
  ueberein. Alle 48 Stage-Zeilen aller sechs Laeufe tragen
  `strip_reference_match:1` und `strip_canaries_intact:1`; kein Lauf brach
  mit einem Hash-, Canary-, Quell- oder Statusfehler ab (Exit 0 in allen
  sechs Laeufen).
- **Quell- und Guard-Pruefung:** Quellplane samplegenau gegen die Kopie je
  Aufruf, Guard-Prefix/Suffix und unbeschriebener Teil der aktiven
  Low/High-Ebenen unveraendert `12345`. Die Canary-Region deckt auch den
  nicht genutzten Teil der `w*h`-Puffer ab; ein Schreiben hinter das
  Streifenende wird dort sichtbar.
- **Session-Zeilen (unveraendert aus S2):** In allen 12 Session-Zeilen
  (sechs Laeufe × zwei ISAs) `identity_checks=19`,
  `first_timed_bytes=1817320`,
  `first_timed_coefficient_hash="56b3d8419c5893ea"`, Scalar/AVX2 gleich;
  `stage_explained_ratio` 0.9765–0.9831. Die Session-Instrumentierung ist
  nicht Teil dieses Slices und blieb unveraendert.

## Negative / Mutationskontrollen (Wegwerfkopie)

In einer Wegwerfkopie auf Basis `d5e016c` mit unveraenderter S3-Datei und
eigenem Build-Verzeichnis (Lane-Klon blieb unberuehrt); der unmutierte
Wegwerf-Bau lief mit `benchmark_wavelet_simd 1 2` Exit 0 und 8
`strip_reference_match:1`-Zeilen. Die Lane-Quelle wurde nach jeder Mutation
wiederhergestellt; die wiederhergestellte Kopie hat dieselbe SHA-256
`5e3a4095185315deff428d303f682eebc2b79890ebe11732211e831fa11057e5`
(23216 Bytes, CRLF-Arbeitskopie) wie die Lane-Datei.

| Mutante | Erwartung | Gemessen |
| --- | --- | --- |
| Letzter Streifen uebersprungen (`i+2<plan.size()` statt `i+1<plan.size()`) | nicht gruen | `benchmark_wavelet_simd 1 2` Exit **1**, `strip result differs from the single-strip reference` |
| Horizontaler Low/High-Zeiger um ein Sample verschoben (`+1`) | Canary rot | Exit **1**, `stage canary changed after the written region` |
| Streifen-Ausrichtung 32 → 31 (`kStripAlignSamples-1`) | nicht gruen | Exit **1**, `strip boundary is not cache-line aligned` |

Eine erste Fassung der zweiten Mutante (letzten Streifen um eine Zeile
verlaengert) las eine Quellzeile hinter dem Quell-Guard und endete mit
Exit 139 (Zugriffsverletzung), bevor eine Canary-Pruefung lief; sie wurde
durch die Zeiger-Verschiebung ersetzt, damit die Canary-Pruefung selbst
ausgeloest wird. Alle drei finalen Mutanten werden rot; die Lane blieb
unveraendert.

## Strict standalone gate

Host wie oben (Windows 11 Pro x86_64, MSVC 19.44.35229.0, CMake/CTest 3.31.12,
Ninja 1.13.2, Python 3.12.10); Ninja Release, Standalone ON, Upstream OFF,
Tests ON, Benchmarks ON, CUDA/Metal/Vulkan OFF,
`HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`, `HYPERCINE_STANDALONE_CTEST_JOBS=1`.
Konfiguriert und gebaut auf dem Code-Commit `1f84180` (Tree
`aebb4e6021bffa90e021bd11840fbd6f82fb0af4`), Worktree beim Konfigurieren
sauber; dieses Receipt-Dokument war zum Gate-Zeitpunkt noch untracked und
nicht Teil des konfigurierten Baums.

```sh
python ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64
```

Ergebnis: **190 registriert, 190 PASS, 0 FAIL, 0 SKIP**, seriell
(`ctest_parallel_jobs: 1`), **2471.68 s**, `100% tests passed, 0 tests failed
out of 190`, `GATE_EXIT=0`:

```json
{"status": "PASS", "registered_tests": 190, "passed_tests": 190, "ctest_parallel_jobs": 1, "system": "Windows", "architecture": "x86_64", "scalar_original_stage_replay": "NOT_RUN", "windows_binaries": "NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate"}
```

Die Zahl 190 entspricht dem S2-Stand; S3 registriert keinen neuen Test und
aendert `CMakeLists.txt` nicht. `scalar_original_stage_replay` bleibt
`NOT_RUN`. Die lokale Gate-Logdatei bleibt ausserhalb von Git; SHA-256
`a5b901863ab0dd5f83acd4aecf5f0d77073335a6bbb0f43d7a4c575e4847d48a`
(32464 Bytes). Hosted CI war zum Zeitpunkt dieses Receipts nicht gelaufen;
hier wird kein Hosted-Gruen behauptet.

## Abgrenzung / NOT_RUN

- Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, keine Aenderung an
  [#69](https://github.com/louis-0hrs/HyperCine/issues/69), keine neuen
  Qualitaets-, Profil- oder Bit-Exaktheitsbehauptungen ueber die vorhandenen
  Tests hinaus.
- NOT_RUN fuer die urspruengliche Windows-Zeitmessung: Linux-x86_64-Ausfuehrung
  (nur Alignment-Verifikation vom 2026-12-22, siehe letzter Nachtrag), macOS,
  ARM64 NEON, Xeon-v4/v2 Bare Metal, AVX-512, CUDA/Metal/Vulkan,
  Upstream-SDK, private Korpora, externes Decode, Hosted CI, Release und
  Produktqualifikation.
- NOT_RUN: Worker-Skalierung mit Streifen (`workers` 12/24/48) und die
  Reproduktion des 8.0×-Worker-Deckels; dieser Slice misst `workers=1`.
- S1-Draft [#613](https://github.com/louis-0hrs/HyperCine/pull/613),
  S2-Draft [#615](https://github.com/louis-0hrs/HyperCine/pull/615) und
  S4–S6 des #75-Slice-Plans bleiben ausserhalb dieses Slices und werden
  nicht editiert.
- Der offene S1-Punkt (w=1-Stabilitaet 2 % auf ruhigem Bare-Metal-Host) und
  die VM-Streuung bleiben offen; die Stage-Aussagen dieses Slices sind die
  Streifen-/Arbeits-Set-Beobachtung, keine Geschwindigkeitszusage.

## Nachtrag 2026-12-22 — 64-Byte-Adresspruefung (Linux, keine Zeitmessung)

Der Fix-Commit `6dffbcea` wurde auf Linux x86_64 (AMD EPYC 7601, GCC 14.2.0,
48 logische Threads, AVX2, keine AVX-512) gebaut: Ninja Release, Standalone
ON, Upstream OFF, Tests ON, Benchmarks ON, CUDA/Metal/Vulkan OFF. Config
Exit 0, Build Exit 0 (`benchmark_wavelet_simd`, `test_wavelet_simd`,
`test_wavelet_simd_packets`).

```sh
./<build>/benchmark_wavelet_simd 1 1   # Exit 0, 12 Zeilen, 8x strip_reference_match:1
./<build>/benchmark_wavelet_simd 1 2   # Exit 0, 12 Zeilen, 8x strip_reference_match:1
./<build>/benchmark_wavelet_simd 1 4   # Exit 0, 12 Zeilen, 8x strip_reference_match:1
./<build>/benchmark_wavelet_simd 1 1 --misalign32
# Exit 1: actual src guard start is not 64-byte aligned (address mod 64 = 32)
ctest --test-dir <build> -R '^wavelet_simd' --output-on-failure
# 2/2 PASS (wavelet_simd_exact 13.43 s, wavelet_simd_packets 3.02 s), Exit 0
```

- **Adresspruefung:** `StripStore` ist ein benchmark-only 64-Byte-Allocator.
  `CheckAlignment()` prueft `guard start`, `active start` und `guard end` fuer
  `src`/`low`/`high`; `StripBoundaries` prueft zusaetzlich jeden
  Streifenstart `src + b*stride`, `low + b*output_stride` und
  `high + b*output_stride` mit `reinterpret_cast<std::uintptr_t>(p) % 64`.
  Alle drei positiven Laeufe (Strips 1/2/4) bestehen die echte Adresspruefung
  und behalten 8/8 `strip_reference_match:1`.
- **Negativkontrolle:** `--misalign32` versetzt die Puffer absichtlich um
  32 Byte; der Lauf endet mit Exit 1 und
  `actual src guard start is not 64-byte aligned (address mod 64 = 32)`.
- **Mutant:** Mit entfernten Adresspruefungen (`RequireAddressAligned` und
  `RequireStripStartAligned` als No-op) endet derselbe `--misalign32`-Lauf
  mit Exit 0 und 8/8 `strip_reference_match:1`; die Negativkontroll-Assertion
  (`Exit != 0`) wird damit rot. Die Lane-Quelle wurde danach wiederhergestellt
  und der restaurierte Bau lieferte fuer `--misalign32` wieder Exit 1.
- **Grenzen:** Diese Linux-Laeufe belegen nur die Adresspruefung und die
  Bitgleichheit der Streifen; sie ersetzen keine Zeitmessung. Die alten
  S3-Zahlen bleiben alignment-unverified. Keine Worker-Skalierung, keine
  Multithread-Aussage und keine Aenderung an #654.
