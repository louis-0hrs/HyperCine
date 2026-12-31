# #75 S5 — Paritaets- und Gate-Begleitung nach S1–S4 (Bit-Exaktheit, Auto=Scalar, eingefrorene Korpora)

Datum: 2026-12-19. Lane: Windows x86_64 CPU/Python, scheduled `wochentags` run.
Slice: nur **S5** aus dem Slice-Plan vom 2026-12-13 auf
[#75](https://github.com/louis-0hrs/HyperCine/issues/75). Gestapelt auf dem
unveraenderten S4 [#654](https://github.com/louis-0hrs/HyperCine/pull/654)
(OPEN, Ready, `isDraft=false`, `MERGEABLE`, `mergedAt=null`). Kein
Produktionscodec, keine `Auto`-Dispatch-Aenderung, kein Merge, kein
Ready-Flip, kein Release.

## Identitaeten und Umfang

- S4-Head `002ca5c51108b2e22c9c3111fa09254caab405b5`,
  Tree `758c42a1fa696a8a454032ecb2da4c1edd32cd2b` (PR #654, Branch
  `measure/issue75-s4-worker-affinity-20261218`); Parent S3-Head
  `02a60a5da56d30435c82142f52d49c4f82bf696d`,
  Tree `79b50fb609d706e9a9f4518100ecfc28ac577a8c` (PR #619, Branch
  `measure/issue75-s3-4k-strips-20261217`).
- Stack-Basis S1-Base `5778a97dbb4bd18b1e35cde7242a2210a20b6bbd`,
  Tree `d8be04fdbe7b318da1f1816975020c08b98be541`
  (`git merge-base 5778a97..HEAD` bestaetigt). Sieben Commits
  `6e7d831`, `215e928`, `10de2d6`, `d5e016c`, `1f84180`, `02a60a5`,
  `002ca5c`.
- Aktuelles `origin/main` bei Beginn des Slices:
  `1828a469b77b46e8c9a7926b8b00c1eb51a74168`,
  Tree `38a3986eefa24032e77c56da64184031aa315513`.
- S5-Branch: `measure/issue75-s5-gate-parity-20261219`. Dieser Slice fuegt
  **nur ein Dokument** hinzu:
  `docs/validation/CPU_WAVELET_SIMD_75_S5_20261219.md`. Keine Aenderung an
  `src/`, `include/`, `upstream/`, `benchmarks/`, `tests/`,
  `docs/validation/CPU_WAVELET_SIMD_75_S1..S4*`, CMake/CTest, Workflows
  oder Corpus; `git status --porcelain upstream/` ist leer (0 Zeilen).

## S1–S4-Diff gegen die S1-Basis: kein Codec- oder Testgeometrie-Eingriff

`git diff --name-status 5778a97..HEAD` (7 Dateien, +1538/−64):

| Pfad | Aenderung | Blob am Head |
| --- | --- | --- |
| `benchmarks/bench_host.h` | +34 | `586af2f3218aa0b5669e3a6066b23465c6ef9120` |
| `benchmarks/benchmark_wavelet_simd.cpp` | +473/−50 | `7c34c2014b364a4b76659dfbda7d177f2610fbe4` |
| `tests/wavelet_simd_frontend.h` | +48/−14 | `ed043a5332a785fe79638399d20c451987da6e2f` |
| `docs/validation/CPU_WAVELET_SIMD_75_S1_20261216.md` | +188 | neu (S1) |
| `docs/validation/CPU_WAVELET_SIMD_75_S2_20261216.md` | +221 | neu (S2) |
| `docs/validation/CPU_WAVELET_SIMD_75_S3_20261217.md` | +287 | neu (S3) |
| `docs/validation/CPU_WAVELET_SIMD_75_S4_20261218.md` | +287 | neu (S4) |

`git diff 5778a97..HEAD -- src include upstream CMakeLists.txt cmake .github tests/fixtures tests/reference_corpus`
ist leer (**0 Dateien, 0 Bytes**). Die Produktions-`Auto`-Dispatch-Quelle
`src/cpu/cpu_isa.cpp` und die Codec-Quellen sind damit unveraendert. Der
einzige Testbaum-Eingriff ist die Test-/Benchmark-Naht
`tests/wavelet_simd_frontend.h`; sie wird nur von
`tests/test_wavelet_simd_packets.cpp` und
`benchmarks/benchmark_wavelet_simd.cpp` inkludiert und hat keinen Treffer in
`src/` oder `include/`.

Unveraenderte Blobs gegenueber der S1-Basis:

| Pfad | Blob | SHA-256 (Blob) |
| --- | --- | --- |
| `tests/test_wavelet_simd.cpp` | `7de76058f19a545948cbbb6ae17fc15d9a1bc0c1` | `8324e2c894c6689bc4f36fb577b7a1857339e8e6be13a1fa279b177a651dd22f` |
| `tests/test_wavelet_simd_packets.cpp` | `bd4f39e7526776dd4802bb6688458500bb67866b` | `5e3011bbb42c42cb56c4bf12c0087c2c4828c8d91593700c51399b702f44c43b` |
| `tests/reference_frame_generator.h` | `a5bc9767adb21b097cd2f09531e928c7b51c8e7b` | `14328b642368ad4b2f1667f9cedac44825e401502d12a7d638bcfcedf2b94672` |
| `cmake/wavelet_simd.cmake` | `dd53273b3110f54135a1e0c9ebd3a68735936b11` | `2af24d26f8e6bd66e91964fbde2f59dcad9893ac23ad0a48edcef68103e41942` |
| `CMakeLists.txt` | `0d7165e441c994cfa17c1f67f196ec39b8585a7e` | `251f6f6c2f4918f1f3628611f346cce0a120f6295b7a5e5e755b6a1d3dc023a2` |

Der benchmark-Quellstand `benchmarks/benchmark_wavelet_simd.cpp` ist
unveraendert gegenueber S3: Blob `7c34c2014b364a4b76659dfbda7d177f2610fbe4`,
normalisierte Blob-SHA-256
`87113a3077fca58963e8063791164e23a24d35039369fe5756e9a0fd1f775024`,
22693 Bytes (Arbeitskopie mit CRLF: SHA-256
`5e3a4095185315deff428d303f682eebc2b79890ebe11732211e831fa11057e5`,
23216 Bytes). `bench_host.h` SHA-256 (Blob)
`a9ef780efcd10b5d8dd91c4209b74c54c1fc5d9c0b47b8e072c2a0ad4c54e52a`;
`tests/wavelet_simd_frontend.h` SHA-256 (Blob)
`ac3d49be5b5b4505d4332d29af7427f3fddd9b0da678205ace666caa8c0a9353`.

## Eingefrorene Korpora, Bit-Exaktheit und Auto=Scalar

- **Fixture- und Reference-Corpus-Baeume unveraendert:** der Baum-Hash der
  expliziten Dateilisten (`git ls-tree -r <rev> -- tests/fixtures tests/reference_corpus | sha256sum`)
  ist an der S1-Basis und am S4-Head identisch:
  `6f89c16eabc2e787a1dd34b16adcdcfc1de7e45e8096a5520bdadc2a44fcf2af`.
- **Gefrorenes Paket:** `tests/fixtures/macos-filmscan3/flat.cfhd` ist an
  beiden Staenden Blob `23b4bcb9f78ec82fc889229132a26bac8020747d`, SHA-256
  `d75e6af7980558e42a520e8ce3bd3513626a854c3210da1c8b78240f4d75d6df`,
  185648 Bytes; `tests/fixtures/standalone/flat.cfhd` ist an beiden Staenden
  Blob `99d04e0ba80077c66c394ed311b09f7a0690dd38`.
  `tests/reference_corpus/manifest.json` ist an beiden Staenden Blob
  `ed275d423e74071e70b2703cee81b5796f6ac75f`, SHA-256
  `8c995f2c86dffadb67c6964d11b1f92921699165f7aeda4253b29c8ff60efd0f`,
  684566 Bytes.
- **Produktions-`Auto` bleibt Scalar:** `src/cpu/cpu_isa.cpp` ist unveraendert
  (`src/cpu/cpu_isa.cpp:88` `ValidatedCpuIsaBackends()` ist leer;
  `:103-110` `ResolveCpuIsa` versucht AVX-512/AVX2/NEON und faellt auf
  `CpuIsa::Scalar` zurueck; `:118-119` `ResolveCpuIsa(CpuIsa::Auto)`).
  `tests/test_wavelet_simd.cpp:139` prueft
  `ResolveCpuIsa(CpuIsa::Auto)==CpuIsa::Scalar` und
  `ResolveCpuIsa(Auto)` in `Invalid(isa)`; die Datei ist gegenueber der
  Basis unveraendert und der fokussierte Test lief gruen.
- **Fokussierte Tests am S4-Head** (`ctest --test-dir <build> -C Release -R '^wavelet_simd' --output-on-failure --no-tests=error`):
  **2/2 Passed**, 0 failed, 0 skipped, 27.13 s
  (`wavelet_simd_exact` 19.61 s, `wavelet_simd_packets` 7.45 s).
  - `test_wavelet_simd.exe` Ausgabe:
    `PASS ISA=2 cases=2174`, `HW_PENDING ISA=3`,
    `PASS: 4348 deterministic cases; all coefficients, guards and repeated calls`
    (4348 = 2174 Scalar + 2174 AVX2, jeweils bit-exakt gegen Scalar mit
    Canaries und wiederholten Aufrufen; AVX-512 ist auf diesem Host
    `HW_PENDING`, nicht ausgefuehrt).
  - `test_wavelet_simd_packets.exe tests/fixtures/macos-filmscan3/flat.cfhd`:
    `PASS: 16 ordered full FS3 frames; frozen first packet; AVX2=1 AVX512=0`
    (16 geordnete volle FS3-Frames, gefrorenes erstes Paket bytegleich,
    AVX2-Paket/Koeffizienten/Tabellen/State gleich Scalar).
- `python -B ci/test_standalone_gate.py`: **49 Tests, OK**, 6.852 s.
- `python -B ci/check_upstream_immutable.py`: **PASS**, Exit 0.
- `python -B ci/test_upstream_immutable.py`: **40 Tests, OK**
  (2 skipped), 0 failures, 95.874 s.

## Host und Konfiguration fuer das Gate

Host: Windows 11 Pro x86_64 Gast (VM), Build 10.0.26100, AMD EPYC 7601,
**16 logische Threads**, AVX2 vorhanden, AVX-512 nicht vorhanden; MSVC
19.44.35229.0, CMake/CTest 3.31.12, Ninja 1.13.2, Python 3.12.10,
FFmpeg 9.0.2 essentials. Provenance: **`VM_GUEST_TOPOLOGY_ONLY`** — keine
Aussage ueber physische Sockets, NUMA-Nodes, CCX-Domaenen oder
L3-Partitionierung. Clocks/Power OS-verwaltet.

Frisches Ninja-Release-Build (`<build>` ausserhalb des Repositories):
Standalone ON, Upstream OFF, Tests ON, Benchmarks ON, CUDA/Metal/Vulkan OFF,
`CMAKE_EXPORT_COMPILE_COMMANDS=ON`, `HYPERCINE_REQUIRE_EXTERNAL_DECODE=ON`
mit den FFmpeg-/FFprobe-Binaries; 148 Ninja-Schritte. `ctest -N` meldet
**190** registrierte Tests (S4 aendert `CMakeLists.txt` gegenueber S3
nicht). Das Receipt-Dokument war zum Gate-Zeitpunkt noch untracked und nicht
Teil des konfigurierten Baums.

## Strict standalone gate auf dem S4-Head

Konfiguriert und gebaut auf dem S4-Head `002ca5c` (Tree `758c42a1`), Worktree
sauber; `TMPDIR`/`TEMP`/`TMP` auf ein Platten-Verzeichnis ausserhalb des
Repositories und ausserhalb jedes Git-Arbeitsbaums gesetzt (dokumentierter
`TMPDIR`-Fall: ohne Platten-`TMPDIR` ist ein `filmscan3`-Export-Fehler kein
Regressionssignal), `HYPERCINE_STANDALONE_CTEST_JOBS=1`:

```sh
TMPDIR=<disk-temp-outside-repo> TEMP=<disk-temp-outside-repo> \
  TMP=<disk-temp-outside-repo> HYPERCINE_STANDALONE_CTEST_JOBS=1 \
  python -B ci/run_standalone.py --build-dir <build> --system Windows --machine x86_64
```

Ergebnis: **190 registriert, 190 PASS, 0 FAIL, 0 SKIP**, seriell
(`ctest_parallel_jobs: 1`), **2622.17 s**, `100% tests passed, 0 tests failed
out of 190`, `GATE_EXIT=0`:

```json
{"status": "PASS", "registered_tests": 190, "passed_tests": 190, "ctest_parallel_jobs": 1, "system": "Windows", "architecture": "x86_64", "scalar_original_stage_replay": "NOT_RUN", "windows_binaries": "NOT REQUIRED: versioned manifests/fixtures; optional NAS corpus is separate"}
```

- `wavelet_simd_exact` **Passed 19.57 s**; `wavelet_simd_packets`
  **Passed 7.31 s**.
- Label-Zeiten (Auszug): `validation` 969.59 s*proc (37 Tests),
  `reference-oracle` 253.86 s*proc (15), `vc5-structure` 224.22 s*proc (6),
  `toolchain` 149.95 s*proc (1).
- Die lokale Gate-Logdatei bleibt ausserhalb von Git: **32456 Bytes**,
  SHA-256 `0c1785c1b701b2f35bc5c69266bdc93303beb821bbddd7811f2331447c21e8c2`.
  Die Gate-Artefakte im Build-Verzeichnis (ausserhalb von Git):
  `standalone-gate.json` 308 Bytes SHA-256
  `46e1933cd64a3db61a660e55801417a910b452cb806c46e71918105669b056cc`,
  `standalone-results.xml` 113724 Bytes SHA-256
  `aa232836598f7851a886be88167b67568236ee6d208bfb77893b3a4206a70eb3`,
  `registered-tests.json` 137846 Bytes SHA-256
  `cf7f268ba6b85d19da3023c13f2535a26a18b799d24e1467f234c591f7cf09f7`.
- Die Zahl 190 entspricht dem S2/S3-Stand; S4 und S5 registrieren keinen
  neuen Test und aendern `CMakeLists.txt` nicht. Das Gate auf dem S4-Head
  `002ca5c` bestaetigt, dass die S1–S4-Folge Bit-Exaktheit, `Auto=Scalar`
  und die eingefrorenen Korpora nicht veraendert hat;
  `scalar_original_stage_replay` bleibt `NOT_RUN`. Hosted CI war zum
  Zeitpunkt dieses Receipts nicht gelaufen; hier wird kein Hosted-Gruen
  behauptet.

## Abgrenzung / NOT_RUN

- Kein Produktionscodec, keine `Auto`-Dispatch-Aenderung, keine Aenderung an
  [#69](https://github.com/louis-0hrs/HyperCine/issues/69), keine neuen
  Qualitaets-, Profil- oder Bit-Exaktheitsbehauptungen ueber die vorhandenen
  Tests hinaus.
- Es wird keine neue Messung aus S1–S4 wiederholt oder veraendert; die
  Benchmark- und Affinitaetszahlen aus S1–S4 bleiben an ihre dort
  dokumentierten Staende gebunden.
- NOT_RUN: Linux-x86_64-Ausfuehrung mit `taskset`; macOS; ARM64 NEON;
  Xeon-v4/v2 Bare Metal; physische Sockets/NUMA/CCX/L3; AVX-512-Ausfuehrung
  (auf diesem Host `HW_PENDING`); `workers` 24/48; Streifen 2/4 oder anderer
  Streifencount; S6-Bare-Metal-Handoff; CUDA/Metal/Vulkan; Upstream-SDK;
  private Korpora; externes Decode; Hosted CI; Release und
  Produktqualifikation.
- S1 [#613](https://github.com/louis-0hrs/HyperCine/pull/613),
  S2 [#615](https://github.com/louis-0hrs/HyperCine/pull/615),
  S3 [#619](https://github.com/louis-0hrs/HyperCine/pull/619) und
  S4 [#654](https://github.com/louis-0hrs/HyperCine/pull/654) bleiben
  unveraendert; S6 ist nicht Teil dieses Slices.
- Der offene S1-Punkt (w=1-Stabilitaet 2 % auf ruhigem Bare-Metal-Host)
  bleibt offen; die VM-Streuung dieses Hosts bleibt eine Einschraenkung.
