<!-- Copyright (c) 2026 HyperCine Contributors.
     Dual-licensed under MIT OR Apache-2.0. See LICENSE-MIT and LICENSE-APACHE. -->

# Portabler Decoder-Readiness-Katalog — Issue #47, Slice S2

**Status: read-only Bestandsaufnahme, Doku-only, 2026-12-15.** Dieser Katalog
ändert keinen Decoder-Code, keine öffentliche API, keine Tests, kein Root-CMake
und nichts unter `upstream/`. Er ist kein Gate-Ersatz und keine Decoder-Freigabe.

**Basis:** `origin/main` `660c3761bb5ba746badc1dcadd8ff8badc6f5577`
(Tree `0748a6375d5dedc23496d6a7c91f80cb87df454f`), der im Slice-Plan gepinnte
Stand. `origin/main` war während der Lane um PR #571 auf `3802f181` vorgerückt;
die Lane blieb auf dem gepinnten Stand, weil die Plan-Sollzahlen daran gemessen
sind. Der Drift-Commit berührt `CMakeLists.txt`, `src/core/filmscan3_memory.*`
und `tests/test_filmscan3_memory.cpp` [M].

**Kennzeichnung:** `[M]` = in dieser Lane gemessen (Befehle und Exitcodes in
§6); `[Q]` = Zitat aus Datei, Commit, Issue oder PR; `[P]` = offen, PENDING
oder in dieser Lane NOT_RUN. Jede Messzahl und jede übernommene Kennzahl trägt
eine dieser Kennzeichnungen; Zeilen- und Commit-Angaben sind Quellenangaben.

## 1. Kurzergebnis

| Frage | Befund | Beleg |
| --- | --- | --- |
| Gibt es auf main einen öffentlichen Decoder-Header oder eine Decoder-API? | **Nein.** Keine Datei unter `include/hypercine` matcht `decod`; 21 öffentliche Header, 0 Decoder-Header. | [M] `git ls-files`; P7-Audit: Decoder-Dateien fehlen auf main [Q] |
| Gibt es einen nativen SDK-freien CPU-Decoder oder eine Frame-Decoder-API? | **Nein.** Nur synthetische Scheduler-, S3-Plane-/Consumer- und Spatial-Scalar-Infrastruktur. | [M] Quellpfade; [Q] `DECODE_TASK_GRAPH_147.md`, `SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md` |
| Welche Decoder-Referenzen existieren? | **Nur historische Refs**, keine auf main und keine Integrationsbasis. | [Q] P7-Audit, Tabelle der fünf `decode-phase3*`-Snapshots |
| Welche Gates sind offen? | P7.B ist durch #13/#16 und gematchte Original-SDK-Pixel blockiert; #47 bleibt OPEN; #14 CLOSED allein genügt nicht. | [M] Issue-States; [Q] Issue #47, Slice-Plan, P7-Audit |
| Was ist in dieser Lane belegt? | 188/188 CTest PASS; 9/9 Scheduler-/Plane-CTests; 10 Portabilitäts-Unit-Tests OK; `include/hypercine` ohne Decoder-Treffer. | [M] §2 |

Der Katalog ist absichtlich read-only: Er beschreibt, was ein späterer portabler
Decoder verwenden *könnte* und was dafür noch fehlt, ohne eine dieser Lücken zu
schließen.

## 2. Messumgebung und Basismessungen

| Punkt | Wert | Beleg |
| --- | --- | --- |
| Host | Linux x86_64, 48 vCPU, GCC 14.2.0, CMake 3.31.6, Ninja 1.13.0, Python 3.12.13 (von CMake gefunden), FFmpeg 7.1.5 | [M] |
| Arbeitsweise | isolierter Lane-Klon, Branch `docs/47-portable-readiness-catalog-20261215`, Basis `660c3761`, umask 022, `TMPDIR=/tmp` | [M] |
| Sichtbare öffentliche Header | 21 Dateien unter `include/hypercine`; 0 Treffer für `decod` | [M] |
| Registrierte Tests | 188 Tests (`ctest -N`) | [M] |
| Fixture | `upstream/Example/videos/CFHDsample422.AVI`, SHA-256 `18baa60e401a9ebddddb5691d1c23c48ab1e26bc6f6cbc1aaa5b00869a2ccb44`; P7-Audit nennt denselben Wert | [M] + [Q] `docs/MACOS_DECODER_READINESS_P7.md:57-60` |

Reproduzierbarkeitsbedingung der Lane: Der Klon muss vollständig (nicht shallow)
sein, weil `test_vc5_synthetic_ledger` intern `git clone --shared` ausführt. In
einem shallow Klon scheitern die beiden VC5-Tests mit je 8 Fehlern und
`git clone --shared` Exit 128; nach `git fetch --unshallow` laufen sie durch.
Das ist eine Umgebungsbedingung, kein P7-/Quellcodefehler [M].

| Befehl (Kurzform) | Exit | Ergebnis | Beleg |
| --- | --- | --- | --- |
| `git ls-files include/hypercine \| grep -i decod` | 1 | 0 Treffer | [M] |
| `git rev-parse origin/main` | 0 | `3802f181` (Drift um PR #571) | [M] |
| `git diff --stat 660c3761..3802f181` | 0 | 4 Dateien: `CMakeLists.txt`, `src/core/filmscan3_memory.{h,cpp}`, `tests/test_filmscan3_memory.cpp` | [M] |
| `cmake -S . -B build-linux -G Ninja -DCMAKE_BUILD_TYPE=Release -DHYPERCINE_BUILD_STANDALONE=ON -DHYPERCINE_BUILD_UPSTREAM=OFF -DHYPERCINE_BUILD_TESTS=ON -DHYPERCINE_BUILD_BENCHMARKS=OFF -DHYPERCINE_ENABLE_CUDA=OFF -DHYPERCINE_ENABLE_METAL=OFF -DHYPERCINE_ENABLE_VULKAN=OFF -DHYPERCINE_REQUIRE_EXTERNAL_DECODE=ON` | 0 | 3,1 s | [M] |
| `cmake --build build-linux --parallel 48` | 0 | 8 s, 137 Schritte | [M] |
| `ctest --test-dir build-linux -N` | 0 | 188 Tests registriert | [M] |
| `ctest --test-dir build-linux -R '^(decode_task_graph_workers_\|decode_s3_plane$\|decoder_attachment_292_)' --output-on-failure` | 0 | 9/9 PASS, 0,62 s | [M] |
| `python3 -B -m unittest discover -s tests/macos_decode_portability -p 'test_*.py' -v` | 0 | 10 Tests OK, 0,022 s | [M] |
| `TMPDIR=/tmp TMP=/tmp TEMP=/tmp ctest --test-dir build-linux --parallel 24 --output-on-failure` | 0 | 188/188 PASS, 0 failed, 179,57 s CTest (`Total Test time`); 179 s Wall-Clock | [M] |
| `sha256sum upstream/Example/videos/CFHDsample422.AVI` | 0 | Hash oben; identisch mit P7-Zitat | [M] + [Q] |

Die 9/9-CTests sind: 4× `decoder_attachment_292_workers_{1,2,4,16}`,
4× `decode_task_graph_workers_{1,2,4,16}` und 1× `decode_s3_plane`
(`tests/decode_task_graph/CMakeLists.txt:23-31,73-79,133-142`; [M]).
Die 188er-Suite enthält zusätzlich die drei P7-CTests `p7_plane_contract`,
`p7_json_contract` und `p7_public_sdk_fixture` (CTest #186–188) [M]. Die 10
Portabilitäts-Unit-Tests sind keine zehn eigenen CTest-Einträge; die
Python-Unit-Suite wurde separat ausgeführt [M].

## 3. Was auf main vorhanden ist

### 3.1 Synthetischer Decode-Task-Graph (privat)

`DecodeTaskGraph` liegt in `namespace hypercine::detail`
(`src/core/decode_task_graph.h:20`), ist eine private C++17-Infrastruktur und
kein öffentlicher Decoder (`docs/DECODE_TASK_GRAPH_147.md:14-20`). Der Graph
akzeptiert nur `GraphProfile::Synthetic`; jeder andere Profilwert wird in
`validate()` abgewiesen (`decode_task_graph.h:23`;
`decode_task_graph.cpp:29`). `run()` läuft höchstens einmal und akzeptiert
1–16 Worker; `run()` lehnt 0 und mehr als 16 ab
(`decode_task_graph.h:356`; `decode_task_graph.cpp:496`).

| Baustein | Pfad:Zeile | Inhalt | Beleg |
| --- | --- | --- | --- |
| Graph-Validierung | `decode_task_graph.h:345-354`; `decode_task_graph.cpp:26-67,69-78` | Topologie, doppelte Keys/Kanten, Zyklen, Profil; wirft vor Worker-Start | [M] + [Q] `DECODE_TASK_GRAPH_147.md:22-28` |
| S2-Completion | `decode_task_graph.h:227-266` | `TaskSpec::published`-Prädikat; Completion nur mit gültiger `BufferVersion` dieser Generation | [M] |
| Publikation | `decode_task_graph.h:140-167`; `decode_task_graph.cpp:166-180` | `TaskContext::publish()` kopiert in graph-eigenen Speicher; Version-Release-Store nach Kopie | [M] |
| Typisierte Plane-Publikation | `decode_task_graph.h:204-212`; `decode_task_graph.cpp:221-259` | `publish_plane()` prüft Extent/Identität/Budget vor der Kopie | [M] |
| Ungetypter Span | `decode_task_graph.h:86-91` | `BufferVersion` trägt Generation, Version, Zeiger, Länge; `valid()` nur über Version | [M] |
| Speicherbudget | `decode_task_graph.h:268-272,322-331`; `decode_task_graph.cpp:185-202` | `kPlaneGenerationBudget = (24u*1024u*1024u)+(2u*1024u*1024u)`; Entscheidung und Buchung in `commit_copy_locked()` | [M] |
| Freigabe bei Stop | `decode_task_graph.cpp:526-544` | `run()` ruft `release_abandoned_locked()` für nicht-`Completed` Knoten nach Worker-Join | [M] + [Q] `DECODER_MEMORY_CONTRACT_AUDIT.md:17-18` |
| Fehler-/Cancel-Pfad | `decode_task_graph.cpp:388-413,493-526` | erster `GraphError` bleibt; `cancel()` setzt Stop; `fail_locked()` gibt selbst nichts frei | [M] |

Die Graph- und Budgetdetails sind in
`docs/DECODER_MEMORY_CONTRACT_AUDIT.md:17-18,24-35,75-135` ausführlich
festgehalten; die dortigen Aussagen sind synthetische Scheduler-Infrastruktur
und ausdrücklich kein PASS für #144/#195 oder Decoder-Readiness [Q].

### 3.2 S3-Plane, Consumer und Attachment (synthetisch)

Die typisierte S3-Schnittstelle existiert auf main:

- `kS3PlaneAlign = 32`, `kS3MaxPlaneBytes = 2u*1024u*1024u`
  (`src/core/decode_s3_plane.h:23-24`).
- `check_signed_plane()` prüft Null, 32-Byte-Datenausrichtung, Extent
  (`width 16..480`/Vielfaches von 8, `height 4..270`; Lowpass mit verdoppelten
  Obergrenzen, ohne exakte Verdopplung zu behaupten), 32-Byte-Pitch, Überlauf
  und `bytes <= kS3MaxPlaneBytes` (`decode_s3_plane.h:45-60,62-84`); die exakte
  Verdopplung erzwingen Consumer und Scalar-Primitive.
- `match_plane_edge()` und `admit_owned_plane()` prüfen Generation, Kanal,
  Wavelet/Band, Transform/Frame und die Datenausrichtung joint
  (`decode_s3_plane.h:112-122,125-155`).
- `consume_wavelet5_lowpass()` validiert vier bereits dequantisierte
  Wavelet5-Bänder (Kanäle Y/V/U, Band 0–3), verlangt eine eigenständige
  Lowpass-Ausgabe mit doppelter Geometrie und ruft dann
  `InverseWavelet5To4()` (`decode_s3_consumer.h:39-40`;
  `decode_s3_consumer.cpp:29-72`).
- `MakeSpatialLowpassTask()` baut den synthetischen Task mit vier Inputs
  (Wavelet5-Band 0–3) und einem Wavelet4-Lowpass-Output; der Callback kopiert
  die graph-eigenen Bytes in `OwnedSignedPlane`-Objekte und publiziert das
  Ergebnis über `publish_plane()` (`decode_s3_attachment.h:8-13`;
  `decode_s3_attachment.cpp:11-62`).

Das Attachment ist ausdrücklich **kein Frame-Decoder**: kein GoPro/CFHD-Parser,
kein Entropie-Decoder, kein CUDA-/Metal-Consumer, keine Änderung an
`upstream/` und keine Änderung der `InverseWavelet5To4`-Arithmetik
(`docs/SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md:5-12`). Die S3-292-Notiz
bestätigt: „bounded synthetic attachment, ready for source review“, aber
„no parser, entropy decoder, temporal inverse, GPU backend, frame-decoder API or
release qualification“ (`docs/SCHEDULER_S3_292.md:5-7`). Ein grüner
Scheduler-Lauf qualifiziert keinen Decoder
(`docs/SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md:165-167`).

### 3.3 Spatial-Scalar-Research-Primitive (privat)

`InverseWavelet5To4()` ist eine private Research-Unit in
`namespace hypercine::detail`; ihr Header sagt ausdrücklich: kein CFHD-Parsing,
kein Temporal-Inverse, kein Decoder-Profil (`src/cpu/decode_spatial_scalar.h:14`).
Die Einheit arbeitet auf vier signierten Wavelet5-Bändern, prüft Identität,
Geometrie, Überlappung und 32-Byte-Ausrichtung und schreibt in einen
Lowpass-Puffer (`decode_spatial_scalar.h:53-63`;
`decode_spatial_scalar.cpp:134-169`). Der Scratch-Speicher ist lokal begrenzt
(`OwnedSignedPlane`, `decode_spatial_scalar.cpp:109-120,156-167`), kein
Graph-Budget und kein Decoder-Output. Der Header verlangt ausdrücklich, dass
ein partieller Output bei Cancel/Exception nicht publiziert wird
(`decode_spatial_scalar.h:56-60`).

### 3.4 Registrierung und Testbelege

`tests/decode_task_graph/CMakeLists.txt` registriert unter anderem:

- `decoder_attachment_292_workers_{1,2,4,16}` (`:23-31`),
- `decode_task_graph_workers_{1,2,4,16}` (`:73-79`),
- `decode_s3_plane` (`:133-142`),
- `scheduler_t4_plane_144_workers_{1,2,4,8}` (`:147-155`).

Die volle Suite am oben gepinnten Basisstand registriert 188 Tests [M]. Die Scheduler-/Plane-Auswahl
oben läuft 9/9 PASS [M]. Die getrennte Portabilitäts-Unit-Suite läuft 10 Tests
OK [M]. Der 147-Doku zufolge registrierte die **graph-only**-Konfiguration in
einem früheren PR-#504-Lauf 31 Tests [Q]
(`docs/DECODE_TASK_GRAPH_147.md:171-205`); das ist eine andere
Konfiguration und kein Widerspruch zu den 188 Tests dieser Lane.

## 4. Was auf main fehlt

| Fehlender Baustein | Befund | Beleg |
| --- | --- | --- |
| `include/hypercine/decoder.h` | **Fehlt.** Keine Datei unter `include/hypercine` matcht `decod`; 21 Header, 0 Decoder-Header. | [M] `git ls-files` Exit 1; [Q] P7-Audit: Decoder-Dateien fehlen auf main (`docs/MACOS_DECODER_READINESS_P7.md:25-27`) |
| Öffentliche Decoder-API | **Fehlt.** `decode_task_graph` ist privat und „does not decode packets, implement codec arithmetic, provide a public decoder API“; `consumer`/`attachment` sind synthetisch. | [Q] `DECODE_TASK_GRAPH_147.md:14-17`; `SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md:5-12` |
| Nativer SDK-freier CPU-Decoder | **Fehlt/noch nicht qualifiziert.** P7.A ist Audit; P7.B ist Implementierung und bleibt blockiert. | [Q] `MACOS_DECODER_READINESS_P7.md:8-10`; Issue #47 Body: P7.B „BLOCKED BY #13/#16“ |
| CFHD/GoPro-Bitstream-Parser, Entropie-Decode, Temporal-Inverse | **Fehlt.** S3 ist nur ein speicherinterner, typisierter synthetischer Pfad. | [Q] `SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md:5-12`; `SCHEDULER_S3_292.md:5-7` |
| Echte Codec-Profile | **Nicht unterstützt.** Nur `GraphProfile::Synthetic`; reale Profile bleiben unsupported. | [Q] `DECODE_TASK_GRAPH_147.md:16-18`; [M] `decode_task_graph.cpp:29` |
| 1080p-FS3-GOP1-Original-SDK-Pixelparität | **PENDING.** Der öffentliche AVI ist eine FFmpeg-Oracle-Baseline, kein qualifiziertes progressives FS3-GOP1-Fixture; `PENDING_MATCHED_ORIGINAL_SDK_OUTPUT`. | [Q] `MACOS_DECODER_READINESS_P7.md:87-89,116-121` |
| Metal-/GPU-Decode | **Nicht implementiert/nicht qualifiziert.** Metal-Decoding ist nicht durch die Encoder-Kernels implementiert; kein CUDA-/Metal-/Vulkan-Lauf in dieser Lane. | [Q] `MACOS_DECODER_READINESS_P7.md:122`; `FFMPEG_VS_GOPRO_DECODER.md:182-187`; [M] Build-Flags `ENABLE_CUDA/METAL/VULKAN=OFF` |
| Erste IDWT-/Output-Stage-Trace | **Nicht gemessen.** Erste abweichende IDWT- oder Output-Stage ist nicht gemessen; Rundung bleibt Hypothese. | [Q] `FFMPEG_VS_GOPRO_DECODER.md:176-186` |
| 4K/8K, Interlaced, FIELDPLUS/GOP2, RGB/RGBA p12 | **Außerhalb des ersten CPU-Gates.** | [Q] `MACOS_DECODER_READINESS_P7.md:116-122`; `DECODE_TASK_GRAPH_147.md:17-18` |

Historische Decoder-Referenzen sind **keine** main-Dateien. Der P7-Audit listet
fünf gelesene Remote-Snapshots [Q]:

| Historischer Ref | Revision | Inhalt | Beleg |
| --- | --- | --- | --- |
| `decode-phase3af` | `9eb9e3d5e39aceb4cf8b17083a83e431272a1aaf` | Decoder-Fassade, Parser, CUDA-Pipeline | [Q] `MACOS_DECODER_READINESS_P7.md:19` |
| `decode-phase3b0` | `7296f6f3b60ae4d9b902415f1a531f20f4ba70ad` | Profil-/Parser-Baseline | [Q] `:20` |
| `decode-phase3b1` | `f1d0fe4258ad70113a9de57e85ab9834d29312cc` | Interlaced-GOP1-Flag und Parser | [Q] `:21` |
| `decode-phase3b2r` | `f433a7491b12b7e053fec0bab48b4ba784e7d3d9` | gleiche Fassade/ Parser wie b1, breitere Temporal-Forschung | [Q] `:22` |
| `decode-phase3b2a` | `1d78fc183ea28c4268345521e83fb2bca3226381` | FIELDPLUS/GOP2, Frame-Auswahl, separater Parser | [Q] `:23` |

Der Audit sagt ausdrücklich: „These older refs are architectural evidence, not
an approved integration base“ (`MACOS_DECODER_READINESS_P7.md:25-27`). Eine
Stichprobe auf dem derzeitigen Remote-Ref `origin/decode-phase3b2a`
(`c4a5e913054819d73dc40d15fde4ffd9f104b5a4`) findet tatsächlich
`include/hypercine/decoder.h`; der Ref ist nicht `main` [M]. Der P7-Snapshot
für denselben Namen ist `1d78fc18` [Q]; beide sind historische Stände und keine
Integrationsbasis.

Der `grep -Rni decod include/hypercine`-Lauf findet nur Status-/Kommentar-
Treffer in Encoder-/Quality-Strukturen, z. B. `bool decoded` in
`include/hypercine/hybrid_encoder.h:36`, den Kommentar in
`include/hypercine/standalone.h:37` und `decoded_pixels_sha256` in
`include/hypercine/phase2c.h:112-113`; keine Decoder-Klasse und kein
Decoder-Header [M]. Die Abwesenheit von `decoder.h` ist damit nicht bloß eine
fehlende Dateinamensübereinstimmung.

## 5. Gates und offene Punkte

| Gate/Punkt | Stand (2026-12-15) | Folge für diesen Katalog | Beleg |
| --- | --- | --- | --- |
| #13 — Decode 3B-2A Q1: CUDA-Sanitizer-Qualifikation und Heap-Corruption-Follow-up | **OPEN** | Blockiert P7.B; kein Decoder-Code in dieser Lane | [M] `gh api`; [Q] Issue #47 Body: P7.B blocked by #13/#16 |
| #16 — Decoder-Mainline-Integration | **OPEN** | Blockiert P7.B; kein gemeinsamer Decoder-Seam auf main | [M] `gh api`; [Q] Issue #47 Body |
| #14 — Decode 3B-2A Q2: Performance-/Allocation-/Provenance-Gates | **CLOSED**, aber **kein Gate-Clear** | #47 nennt weiter #13/#16 als P7.B-Blocker; der Slice-Plan hält fest: „#14 is closed but does not clear those gates“ | [M] `gh api`; [Q] Issue #47 Body; Slice-Plan-Kommentar 7750245427 |
| #45 — Metal FilmScan3 4K; 8K/12K/17K Memory | **OPEN**, Encoder-Priorität | Kein P7.B-Fortschritt; #45 arbeitet am Encoder, nicht am Decoder | [M] `gh api`; [Q] Issue #47 Body: #44/#45 haben Vorrang und arbeiten am Encoder |
| #47 — macOS P7, CPU-GOP1 erst nach Safety-Gates | **OPEN** | P7.B bleibt offen; P7.A ist Audit | [M] `gh api`; [Q] `MACOS_DECODER_READINESS_P7.md:155-157` |
| P7.A — Audit/Doku/FFmpeg-Baseline | **vorhanden**, review-fähig | Kein nativer Decoder; P7.B bleibt gated | [Q] `MACOS_DECODER_READINESS_P7.md:8-10` |
| P7.B — nativer SDK-freier CPU-Decoder | **BLOCKED** | Kein Code/Branch/PR in S2 | [Q] Issue #47 Body; `MACOS_DECODER_READINESS_P7.md:9-10,116-122` |
| Gematchte Original-SDK-Pixel | **PENDING** | Öffentliche FFmpeg-Baseline ist kein SDK-Pixelvergleich | [Q] `MACOS_DECODER_READINESS_P7.md:87-89`; `FFMPEG_VS_GOPRO_DECODER.md:176-187` |
| Native macOS-Ausführung | **NOT_RUN in dieser Lane** | Nur Zitat: PR #83 lieferte 28/28 Standalone und 2/2 Audit; #47-Kommentar 6238353269 nennt P7-Audit 3/3. Kein heutiger Mac-Lauf. | [Q] `MACOS_DECODER_READINESS_P7.md:150-153`; Issue #47 Kommentar 6238353269 |
| Metal-/GPU-Ausführung | **NOT_RUN/NICHT IMPLEMENTIERT** | Keine Metal-/CUDA-/Vulkan-Decode-Behauptung | [Q] `MACOS_DECODER_READINESS_P7.md:122`; `FFMPEG_VS_GOPRO_DECODER.md:182-187` |
| S2-Mutationskontrolle | **NICHT AUSGEFÜHRT** | Read-only-Katalog ändert kein Verhalten; stattdessen Pfad-Stichprobe `test -e` und `git ls-files` | [M] Dateiprüfung; siehe §6 |

Querschnittsnotiz: Ein grüner Scheduler-/Plane-Lauf ist kein Decoder-Nachweis
(`SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md:165-167`); die
`DECODER_MEMORY_CONTRACT_AUDIT`-Notiz gilt ausdrücklich nur für den
synthetischen Scheduler und nicht als PASS für #144/#195 oder Decoder-Readiness
(`DECODER_MEMORY_CONTRACT_AUDIT.md:17-18`). Die FFmpeg-Messung bleibt ein
unabhängiger Oracle- und Rounding-Vergleich; sie belegt keine SDK-Pixelparität
(`MACOS_DECODER_READINESS_P7.md:87-93`; `FFMPEG_VS_GOPRO_DECODER.md:176-187`).

## 6. Reproduktion und Pfad-Stichprobe

Alle Befehle aus §2 liefen im Lane-Klon mit `TMPDIR=/tmp`. Die
Pfad-Stichprobe (`test -e`) fand jede im Slice-Plan genannte Datei vorhanden:
`docs/MACOS_DECODER_READINESS_P7.md`,
`docs/DECODER_MEMORY_CONTRACT_AUDIT.md`,
`docs/DECODE_TASK_GRAPH_147.md`,
`docs/SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md`,
`docs/FFMPEG_VS_GOPRO_DECODER.md`, die neun Quell-/Header-Dateien unter
`src/core` und `src/cpu`, `tests/test_decode_spatial_scalar.cpp`,
`tests/decode_task_graph/` und `tests/macos_decode_portability/` [M]. Die
Mutation ist für S2 nicht sinnvoll, weil der Katalog kein Verhalten ändert;
die Pfad-Stichprobe ist die Negativkontrolle gegen eine erfundene
Implementierung: `git ls-files include/hypercine | grep -i decod` bleibt Exit 1
[M].

## 7. Quellen

- Slice-Plan: Issue #47, Kommentar
  [7750245427](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-7750245427)
  (2026-12-15).
- P7-Audit: `docs/MACOS_DECODER_READINESS_P7.md`, insb. `:8-10`, `:17-27`,
  `:87-89`, `:116-122`, `:150-157`.
- Memory-/Scheduler-Audit: `docs/DECODER_MEMORY_CONTRACT_AUDIT.md`, insb.
  `:17-18`, `:24-35`, `:75-135`.
- Graph-/Scheduler-Doku: `docs/DECODE_TASK_GRAPH_147.md`, insb. `:12-28`,
  `:171-207`.
- S3-Entwurf: `docs/SCHEDULER_S3_DECODER_ATTACHMENT_DRAFT.md`, insb. `:5-16`,
  `:147-167`.
- S3-Qualifikation: `docs/SCHEDULER_S3_292.md`, insb. `:5-7`.
- FFmpeg-/GoPro-Vergleich: `docs/FFMPEG_VS_GOPRO_DECODER.md`, insb. `:176-187`.
- Quellcode: `src/core/decode_task_graph.{h,cpp}`,
  `src/core/decode_s3_plane.h`, `src/core/decode_s3_consumer.{h,cpp}`,
  `src/core/decode_s3_attachment.{h,cpp}`,
  `src/cpu/decode_spatial_scalar.{h,cpp}`.
- Tests: `tests/decode_task_graph/CMakeLists.txt`,
  `tests/decode_task_graph/`, `tests/macos_decode_portability/`.
- Issue-/PR-Status: GitHub API für #13, #14, #16, #45, #47 und PR #83,
  abgefragt 2026-12-15; PR #83: merged, Merge-Commit
  `7520246403f406194aa9f9325eb967b76bfbb2a7`; Issue #47 Kommentar
  [6238353269](https://github.com/louis-0hrs/HyperCine/issues/47#issuecomment-6238353269)
  nennt 3/3 Audit und 28/28 Standalone.

Kein Merge, `main`-Push, Force-Push, Tag oder Release in dieser Slice. Der
Katalog ist ein read-only Zwischenstand für die spätere Gate-Entscheidung, keine
Freigabe von P7.B.
