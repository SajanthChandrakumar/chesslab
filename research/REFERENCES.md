# ChessLab – Quellcode- & Lizenzaudit der Referenzprojekte

Vollständige quellcodebasierte Untersuchung aller **10 Referenz-Repositories** (mit vollständigen 40-stelligen Commit-SHAs, exakten Quelldateien, Funktionen und verifizierten Lizenzen) sowie aller **5 offiziellen Dokumentationen**. Stand der Prüfung: **`2026-12-09`**.

---

## 1. Übersichtstabelle (10 Referenz-Repositories)

| # | Repository | Branch | Vollständiger Commit-SHA | Stack | Verifizierte Lizenz | Wiederverwendbarkeit |
|---:|---|---|---|---|---|---|
| 1 | `official-stockfish/Stockfish` | `master` | `feb944e2d7a5549e46a7fa741422e2729b4be706` | C++ (UCI Engine, SF19+) | **`GPL-3.0-or-later`** (`Copying.txt`) | Externer UCI-Subprozess (kein C++-Linking) |
| 2 | `lichess-org/lila` | `master` | `768292f8177523dc4b44698d77b3ad0e62722a3a` | Scala 3 / TS (`scalachess`/`scalalib`: MIT) | **`AGPL-3.0-or-later`** (`LICENSE`, `COPYING.md`) | **Kein Code kopieren** — nur Clean-Room-Mathematik / MIT-Upstream |
| 3 | `T-Julsgaard/Chess-Review` | `main` | `6f52778a35891adc5ca94867611e9d9738555de8` | JS ESM MV3 Browser Extension | **`GPL-3.0`** (4 MP3s kommerziell!) | Konzepte / Clean-Room (Code nur unter GPLv3; Audio verboten) |
| 4 | `cooperbuilds/chess-game-analyzer` | `master` | `ddcb10d05f222ebfaad99142de28696e4a9aa100` | TS / Next.js 16 / React 19 | **Keine Lizenz (All Rights Reserved)** | **Absolutes Kopierverbot** — nur Negativ-/Konzeptanalyse |
| 5 | `Ginzoh/chess-review` | `main` | `262bec9042b7159336d9dfec65ebf3ed5ba599ee` | JS ESM SPA + Node Proxy | **Keine Lizenz (All Rights Reserved)** | **Absolutes Kopierverbot** — starke Konzepte (Clean-Room) |
| 6 | `henrikamnas/chess-analyzer` | `main` | `53b90444b28aba064536fe24ac1701d614ceba15` | TS / React 19 / Vite 8 SPA | **`GPL-3.0-or-later`** (`LICENSE`, `package.json`) | Konzepte / Clean-Room (Code nur unter GPLv3; CC0-Daten nutzbar) |
| 7 | `GuillaumeSD/Chesskit` | `main` | `9622d502ab9fc84fc1486e22310a7df229a37e93` | TS / Next.js 16 / React 19 | **`AGPL-3.0`** (`LICENCE`/`COPYING.md`; `package.json` widerspricht: `GPL-3.0-only`) | **Kein Code kopieren** (AGPL + CC-BY-NC-Assets + Quellcode-Bugs) |
| 8 | `DanielTomaro13/ChessAnalysis` | `main` | `f129e09d9a4347d2e1746b1cd096507f8ad4e6a0` | JS / React 18 / Vite 6 PWA | **`MIT`** (SF10-Binary: GPL) | **MIT-Algorithmen nutzbar** (mit Attribution; kein SF10-Binary) |
| 9 | `StephanAkkerman/chess-game-analyzer` | `main` | `73c6de1bdf9fff7e0479d934a30bfe629c821815` | Python FastAPI / SQLite / Docker | **`MIT`** (`LICENSE`, `pyproject.toml`) | **Direkte Architektur- & Python-Code-Vorlage (MIT)** |
| 10 | `TxClaudes/chess` | `main` | `6fa47bb94f76b44596825d332dce7604d07f554e` | Python Flask / `python-chess` | **Keine Lizenz (All Rights Reserved)** | **Absolutes Kopierverbot** — starke Konzepte (Clean-Room) |

*(Begleitende Upstream-Prüfungen: `niklasf/python-chess` = **`GPL-3.0-or-later`**; `lichess-org/scalachess` `19e9ef9fb99d2bb4dff8968d733335850f4a99d1` = **`MIT`**; `lichess-org/scalalib` `d5eceb91153d97d2ee49cedc519243c7950167a2` = **`MIT`**; `lichess-org/chess-openings` = **`CC0-1.0`**.)*

---

## 2. Systematische Vergleichsmatrix (Kern-Dimensionen)

| Projekt | Stockfish-Setup | Eval-Formel | Klassifizierung | Accuracy | Mattbehandlung | Brilliant / Great / Miss | Taktik / Coaching | Tests |
|---|---|---|---|---|---|---|---|---|
| **Stockfish** | Nativ C++, 19 UCI-Optionen, `UCI_ShowWDL`, `go nodes`/`depth` | Material-basiertes WDL (`a(material)`), `+100 cp` = 50 % LTC-Win | — | — | `VALUE_MATE=32000`, TB `±20000`, `score mate 0` bei Terminal | — | Nur intern (`FullThreats` NNUE) | Umfangreich (`tests/*.py`, `reprosearch.sh`, CI) |
| **Lichess (`lila`)** | Fishnet: `100k–5M` Nodes, `Threads=1`, `MultiPV=1`, rückwärts in 6-Ply-Chunks | `Win% = 50 + 50*(2/(1+e^-0.00368208*cp)-1)` | 3 Stufen (`Advice.scala`: **5/10/15 %** Win%-Drop) | `103.1668*e^-0.04354*d - 3.1669 + 1`; Volatilitäts-Mittel + Harm.-Mittel (Floor `1.0`) | `MateCreated`/`MateLost` (`±700`/`±999` cp); `MateDelayed` ignoriert | Keine (`retroCtrl` für Learn-from-Mistakes) | Client-Board-Motive (`boardAnalysis.ts`: Pins, SEE, Checkable, Trapped) | Scala `munit` (19 Accuracy-Tests, Fishnet-Golden) + Playwright |
| **T-Julsgaard** | SF18 Lite d16 / SF19 Lite `20k` Nodes; **Cold-TT + Paired Root `searchmoves`** + bg MultiPV 2–3 | SF18 Logistic `α=0.21368`; WDL `(W+D/2)/1000`; SF19 `α=0.36821` | 10 Klassen (`wpDrop < 2/5/10/20%`), Book-Blunder-Gate (`<5%`) | Mittelwert von `100*e^-21.427*loss` (exkl. Forced) | Pre-Engine `terminalScore`; striktes `mate===0`-Verbot; 7 Mattregeln | **3-Ply-Lasting-Offer-Opfer** + Voluntariness; Great MultiPV≥5%; Miss | 1'103-Zeilen deterministischer Erklärer (16 Sprachen) + 702 KB EPD-Buch | **179** `node:test`-Dateien + CI + Benchmarks |
| **StephanAkkerman** | SF17.1 nativ (Docker) + SF19 WASM (Device-Mode); d16/15s, `MultiPV=1` + `root_moves`-2nd-Search | `EVAL_CAP=1000`, Lichess Win% + Accuracy (`+1` Bonus) | 10 Klassen auf **flachem CP-Loss** (`50/100/300`) | Exakte Lichess-Volatilitäts- + Harm.-Accuracy (exkl. Book) | `MATE_SCORE=10000`, Syzygy WDL+DTZ, Terminal-Kurzschluss | 1-Ply-Opfer (`>=2`); Great `abs<=100` & 2nd `<= -200`; Miss | 8 Fehlerkategorien, `explain.py` (20-Ply-Ursache), `weaknesses.py`, `plans.py`, Anki-SRS | **18** `pytest`-Module (~120 KB) + CI (`pytest`, `ruff`, `codeql`) |
| **TxClaudes** | N×1-Thread native SF-Prozesse, `ucinewgame` pro Stellung, d18 (oder `nodes`), `MultiPV=2` | Lichess Win% (`0.00368208`); optional separates `accuracy_win_k` | 11 Klassen (`0/2/5/10/20%`), Forced vor Book | Lichess-Exp (`decay=0.055`, `+1`), Volatilität+Harm. (Floor `10`) oder Power-Mean | Explizite **4-Fälle-Matt-Tabelle** (`hopeless_cp`, `easy_mate_shortened`) | Dual-Opfer (`line_sacrifice` 8-Ply + `leaves_piece_en_prise`); 4 Great-Filter; Miss | Kein Coaching (nur Debug-CLI `explain_move.py`) | 5 `pytest`-Dateien (~48 Tests) + Multi-Start-Kalibrierung (`calibrate.py`) |
| **Ginzoh** | SF19 WASM (1 Worker, **1 Thread**), **`EVAL_SCALE=0.8`**, `go depth D movetime T`, **Pass-2 Mate Hunt** | Lichess Win% + **`effectiveLoss`** (CP-Floor `4/Pawn`, Mate-Floors) | 10 Klassen (kein `book`), `<2/5/10/20%` auf `effectiveLoss` | Lichess-Exp (ohne `+1`), **`MATED_ACCURACY_CAP=80`**, plain Mean + Linear-Map (`1.944x-93.5`) | Pre-Engine Terminal + Pass-2 Mate Hunt (`cp>=300`, `d+10`, `2.5s`, `i+1`) | SEE auf `move.to >= 1.5` (nur `isBest`); Great `gap>=15%`; `missedWin` | Null-LLM-Coach: SEE, `materialLossInLine` (6-Ply), Pins/Skewers/Overloads/Back-Rank, 16 Konzepte | 10 Test-Skripte (inkl. 100 %-SAN-Legalitätstest) + 11 Kalibrierungs-Skripte |
| **henrikamnas** | SF19 WASM Lite d16 (Pool 1–4) + Full d22/3s; bg MultiPV=2 Great-Pass; Maia-1 TS-CNN | Lichess Win% + log-ACPL-Rating-Tabellen (7 Site×Modus-Kurven) | 6 Basis-Labels (`5/10/20%`) + `allowsMate()` + `THROWN_CP` + UI `📖/!!/!` | Ungewichtetes Mittel + Harm.-Mittel (kein `+1`, Book enthalten) | Diskriminierter `Score`-Typ, `mate: ±0.5` Terminal, `allowsMate()`-Floor | Null-Move-Vergleich + 1-Recapture-Opfer; Great `gap>=12%` + `lateFind`-Tiefe | 8 Taktik-Motive (`tactics.ts`), `patterns.ts` (**Undecided-Filter `10–90%`**), Leitner-SRS, Opening-Trainer | **0** Unit-Tests (`tsc` + `oxlint` nur) |
| **DanielTomaro13** | SF10 HCE WASM (1 Worker, warm TT, `MultiPV=2`, d13, Bound-Filter) | Lichess Win% (ungekappt) | 10 Klassen auf reinem `winLoss` (`<2/5/10/20%`) | Lichess Volatilität + Harm.-Mittel (Floor `0.5`) | `terminalEval` vor Engine (`±100000`) | Volle Board-SEE `>= 2` (`offersSacrifice`); Great `onlyMove >= 10%`; Miss | Kein Move-Coaching; 4-Feld-FEN-Book/Explorer, Mistake-Harvester | **0** Tests |
| **Chesskit** | 11 SF-WASM-Varianten (SF18 Lite d14, `MultiPV=3`, warm TT, `position fen`, kein Bound-Filter) | Lichess Win% (clamped `±1000`) | 10 Klassen (`Opening`, `Forced`, `Splendid`, `Perfect`, ..., kein `Miss`) | Lichess Volatilität + Harm.-Mittel (Floor `10`) | Checkmate/Stalemate vor Engine; Bugs bei `mate===0` & `!0` falsy | PV-Material-Diff (`Splendid`); `Perfect` mit `!0`-Bug & Horizon-Trigger | Keine Taktik/Erklärungen; 452 KB Piece-Placement-Book | **0** Tests, keine CI |
| **cooperbuilds** | SF18 Lite WASM (Pool 1–4), `ucinewgame` je Ply, d15, `MultiPV=2`, **kein Bound-Drop** | Lichess Win% (clamped `±1000`) | 14 Klassen (hybrid CP + Win%); **Bug:** `miss` überschattet `blunder` | Ungewichtetes arithmetisches Mittel | **Bug:** kein Terminal-Kurzschluss → Mattzug bekommt ~8.5 % Accuracy | Naive `isSquareHanging` ohne SEE (normale Abtausche → `brilliant`!) | Nur `findHangingPieces` ohne SEE + statische Templates + Endgame-Subtypen | **0** Tests, keine CI |

---

## 3. Detail-Audits je Referenzprojekt (Quelldateien, Funktionen & Befunde)

### 3.1 `official-stockfish/Stockfish` (`feb944e2d7a5549e46a7fa741422e2729b4be706`)
- **Architektur & UCI:** `src/uci.cpp`, `src/ucioption.cpp`, `src/engine.cpp:75-145` (19 UCI-Optionen inkl. `Threads`, `Hash`, `Clear Hash`, `MultiPV`, `UCI_ShowWDL`, `SyzygyPath`, `EvalFile`). Einzelnes einheitliches NNUE-Netz in SF19 (`src/nnue/nnue_architecture.h`, `FullThreats` + `PP_3Wide` + `K32H3`).
- **WDL & `NormalizeToPawnValue`-Evolution:** `NormalizeToPawnValue = 356` (SF16.1) wurde ab SF17 entfernt und durch materialabhängige kubische Polynome in `UCIEngine::win_rate_params` (`src/uci.cpp:540-608`) ersetzt: `m = clamp(material, 17, 78) / 58.0`, `as = {-142.72052667, 372.35176398, -340.71073572, 415.23490212}`, `bs = {5.93832785, 15.61267078, -30.57816876, 69.63866711}`, `to_cp = round(100 * v / a)`. **`+100 cp` entspricht exakt 50 % LTC-Selbstspiel-Gewinnwahrscheinlichkeit** — da `as`/`bs` pro SF-Version wechseln, liefert `UCI_ShowWDL true` die einzige versionsstabile WDL-Grundlage.
- **Lazy-SMP-Nichtdeterminismus (`Threads > 1`):** 4 Quellcode-Ursachen verifiziert: lockless racy TT (`src/tt.cpp:119-147`), geteilte `RelaxedAtomic`-NUMA-Histories (`src/history.h:71`), Thread-ID-Diversifikation (`src/search.cpp:394,1082`) und asynchroner Stop/Thread-Voting (`src/search.cpp:2165-2192`, `src/thread.cpp:347-398`). Unter `Threads = 1` nach `ucinewgame` deterministisch (`tests/reprosearch.sh`).
- **Strikte Eingabevalidierung (SF19):** Ungültige FENs/Züge beenden Stockfish mit `CRITICAL ERROR` + `std::exit(1)` (`tests/instrumented.py:TestInvalidFEN`).

### 3.2 `lichess-org/lila` (`768292f8177523dc4b44698d77b3ad0e62722a3a`)
- **Formeln (`scalachess` `core/src/main/scala/eval.scala`, `lila` `modules/analyse/src/main/AccuracyPercent.scala`):**
  - `WinPercent`: `50 + 50 * (2 / (1 + exp(-0.00368208 * clamp(cp, -1000, 1000))) - 1)`.
  - `AccuracyPercent.fromWinPercents`: `clamp(103.1668100711649 * exp(-0.04354415386753951 * drop) - 3.166924740191411 + 1, 0, 100)`.
  - `gameAccuracy`: Sliding Window `clamp(floor((N-1)/10), 2, 8)`, **Populations-Standardabweichung** (`scalalib/Maths.scala:71-76`, geclamped `[0.5, 12.0]`), 50/50-Mittel aus gewichteter und harmonischer Accuracy (Floor `max(1, a)`).
- **Klassifizierung (`modules/tree/src/main/Advice.scala:34-115`):** `CpAdvice` nutzt `delta >= 0.1 / 0.2 / 0.3` auf `[-1, +1]` (= **5 % / 10 % / 15 % Win%-Verlust**). `MateAdvice` behandelt `MateCreated` (`<-999` Inacc, `<-700` Mistake, sonst Blunder) und `MateLost` (`>999` Inacc, `>700` Mistake, sonst Blunder); `MateDelayed` wird nicht bestraft.
- **Fishnet (`modules/fishnet/src/main/Work.scala:79-83`, `lichess-org/fishnet/src/queue.rs`):** `100k` (`autoTutor`), `300k` (`autoHunter`), `1M` (`manualRequest`), `5M` (`officialBroadcast`); `cores` Single-Thread-Prozesse, Rückwärtsanalyse in 6-Ply-Chunks mit 1-Ply-Überlappung.
- **Lizenz:** `AGPL-3.0-or-later` → striktes Kopierverbot; nur Clean-Room-Nachimplementierung der dokumentierten Mathematik (MIT-Upstream `scalachess`/`scalalib` dokumentiert).

### 3.3 `T-Julsgaard/Chess-Review` (`6f52778a35891adc5ca94867611e9d9738555de8`)
- **Goldstandard-Suchprotokoll (`lib/calibrated-search.js:analyseCalibratedPosition`, `engine/uci.js`):** Cold-TT (`ucinewgame` + `Clear Hash` + `isready`), volle Zughistorie (`position fen <init> moves ...`), Bound-Filter, **Paired Root Evaluation** (`searchmoves <played>` bei `played !== bestmove`), `UCI_ShowWDL = true`, Pre-Engine `terminalScore` (`analysis.js:1059-1083`), striktes Verbot von `mate === 0`.
- **Scoring & Brilliant (`lib/public-scoring.js`, `analysis.js:1150-1339`):** SF18 `expectedPoints` (`α = 0.213677`), `publicMoveQuality = 100 * exp(-21.427 * loss)`, Forced-Züge aus Accuracy ausgeschlossen, Book-Blunder-Gate (`wpDrop < 5 %`). Brilliant nutzt legalen Exchange-Tree (`exchangeGain`), `couldBeSaved` und 3-Ply-Lasting-Offer-Prüfung (`hasLastingOffer` + `shortCaptureGain`) sowie MultiPV=2-Pflicht in klar gewonnenen Stellungen (`>= +5`).
- **Coaching & Tests:** 1'103-Zeilen deterministischer Erklärer (`lib/move-explanation.js`), 179 `node:test`-Suites, Benchmarks (`docs/benchmarks/2026-10-30-engine-depths/RESULT.md`: `ucinewgame` ohne redundantes `Clear Hash` spart ~28 % Zeit bei `0.0000000000` Accuracy-Differenz).
- **Lizenz:** `GPL-3.0` (4 Move-MP3s unter kommerzieller Einzellizenz — strikt nicht übernehmbar).

### 3.4 `StephanAkkerman/chess-game-analyzer` (`73c6de1bdf9fff7e0479d934a30bfe629c821815`)
- **Architektur (`src/chess_analyzer/`):** FastAPI + SQLite (`web/store.py`) + `python-chess` + Stockfish 17.1 + Docker Multi-Arch (`deploy/stockfish.sh` wählt zur Laufzeit AVX2/ARMv8-Dotprod).
- **Stärken (MIT-lizenziert, direkt adaptierbar):** Rückwärts-4-Tier-Skip (`engine.py:610-630`: Book → Syzygy → Forced-Reuse → Engine), selektive 2.-Zug-Suche per `root_moves`-Ausschluss (`_search_second`), exakte Lichess-Accuracy (`accuracy.py`), 1'217-Zeilen deterministischer Erklärer (`explain.py`: 20-Ply-Ursachenkette `_origin`), statistische Schwächenanalyse (`weaknesses.py`), 18-Eröffnungen-Bauernhebel-Tracker (`plans.py`), Anki-SRS-Puzzles (`puzzles.py`), 18 `pytest`-Module mit `FakeEngine` + CI.
- **Schwächen (in ChessLab zu verbessern):** Flache CP-Loss-Klassifizierung (`50/100/300`), nur 1-Ply-Opferprüfung (`material_offered`), unkalibrierte Rating-Tabelle.

### 3.5 `TxClaudes/chess` (`6fa47bb94f76b44596825d332dce7604d07f554e`)
- **Starke Konzepte (KEIN Code kopieren — keine Lizenz!):**
  - Entkoppelte Pure-Data-Klassifizierung (`review/classify.py:classify_move`), N×1-Thread-Prozesspool mit `game=object()` (`ucinewgame` pro Stellung, `review/engine.py`), Debug-Trace-CLI (`tools/explain_move.py`).
  - Explizite **4-Fälle-Matt-Übergangstabelle** (`point_loss_class`: `hopeless_cp = -600`, `easy_mate_shortened = 3`).
  - Dualer Brilliant-Detektor (`review/material.py:line_sacrifice` + `leaves_piece_en_prise`) und 4 explizite Great-Ausschlussfilter (Recapture, Easy Capture, Escaping Cheaper Attacker, Schach/Damenumwandlung).
  - Multi-Start-Hold-out-Kalibrierung (`tools/calibrate.py`: Filter ab `2023-01-01` gegen alte CAPS1-Reviews, 75/25 Hold-out, exakte Log-Odds-Umskalierung).

### 3.6 `Ginzoh/chess-review` (`262bec9042b7159336d9dfec65ebf3ed5ba599ee`)
- **Starke Konzepte (KEIN Code kopieren — keine Lizenz!):**
  - Empirische Entdeckung der SF18→SF19-CP-Skalierungsverschiebung (`public/js/evalscale.js`: `EVAL_SCALE = 0.8`).
  - Kombiniertes `go depth D movetime T` (`analysis.js:positionTimeCap`), selektiver **Pass-2 Mate Hunt** (`huntForMates`: `cp >= 300`, `depth+10`, `2.5 s`, automatisches `i+1`-Follow-up).
  - `effectiveLoss` mit CP-Floor in entschiedenen Stellungen (`FLOOR_PER_PAWN = 4`) + `MATED_ACCURACY_CAP = 80` (vermindert Matt-Bias).
  - Deterministischer Null-LLM-Coach (`chessutils.js`, `concepts.js`, `insights.js`, `coach.js`: `materialLossInLine` über 6 Plies + automatischer SAN-Legalitätstest `scripts/coachtest.mjs`).
  - **Gefundener Quellcode-Bug:** `trappedPieces` in `coach.js:232` übergibt falsche Seite für `after.turn()` → Dead Code; Brilliant-SEE prüft nur `move.to`.

### 3.7 `henrikamnas/chess-analyzer` (`53b90444b28aba064536fe24ac1701d614ceba15`)
- **Starke Konzepte (`GPL-3.0-or-later` — Clean-Room):**
  - Hybrid-Klassifizierung (`src/analysis.ts:217-245`): Win%-Loss (5/10/20 %) + `allowsMate()`-Floor + `THROWN_CP`-Guard (`>= 300 cp` und `>= 25 %` des Vorsprungs).
  - Null-Move-Vergleich + 1-Recapture für Brilliant (`src/brilliant.ts`), `lateFind`-Tiefe für Great (`src/greatMoves.ts`).
  - **Undecided-Position-Filter (`10 <= myWin <= 90`)** in `src/patterns.ts` gegen Garbage-Time-Verzerrung bei Schwächen- und Zeitnot-Statistiken.
  - Empirische Site×Zeitkontrolle-log-ACPL-Tabellen (`RATING_TABLES`), 3-Stufen-Puzzle-Hints, 4 %-WinLoss-Alternativenprüfung, transpositionssicherer Opening-Trainer.
- **Schwäche:** 0 automatisierte Unit-Tests.

### 3.8 `DanielTomaro13/ChessAnalysis` (`f129e09d9a4347d2e1746b1cd096507f8ad4e6a0`)
- **Stärken (`MIT`, Code wiederverwendbar mit Attribution):** Saubere LVA-SEE-Opferprüfung (`src/lib/analysis.js:see`, `offersSacrifice`), `terminalEval`-Kurzschluss, `lowerbound|upperbound`-Filter (`src/lib/engine.js:parseInfo`), Lichess-Volatilitäts-Accuracy (`colorAccuracies`), 4-Feld-FEN-Book (`src/lib/openings.js`).
- **Schwächen:** Veraltetes Stockfish 10 HCE (GPL-Binary nicht übernehmen), 0 Tests, Cache-Key ohne Tiefe.

### 3.9 `GuillaumeSD/Chesskit` (`9622d502ab9fc84fc1486e22310a7df229a37e93`)
- **Lizenz & Risiko:** `AGPL-3.0` (`LICENCE`/`COPYING.md`, Widerspruch zu `package.json`), viele CC-BY-NC/Freeware-Figurensets → kein Code und keine Assets übernehmen.
- **Verifizierte Bugs (Gegenbeispiel für ChessLab):** `!lastPositionAlternativeLineWinPercentage` (`moveClassification.ts:154,204`) wertet `0 %` (Schwarz-Matt) als falsy; `index % 2 === 0` in `accuracy.ts`/`estimateElo.ts`; kein `lowerbound`/`upperbound`-Filter; `position fen` ohne Zughistorie; 0 Tests.

### 3.10 `cooperbuilds/chess-game-analyzer` (`ddcb10d05f222ebfaad99142de28696e4a9aa100`)
- **Lizenz & Gegenbeispiele (keine Lizenz — kein Code):** Verwendet undokumentierte `/callback/...`-Endpunkte (Verstoss gegen unsere API-Regel); fehlender Terminal-Kurzschluss lässt den Mattzug auf ~8.5 % Accuracy abstürzen; `miss` steht vor `blunder` und überschattet normale Blunder; `isSquareHanging` ohne SEE markiert normale Damenabtausche als `brilliant`; 0 Tests.

---

## 4. Verifizierte offizielle Dokumentationen (5 Quellen)

1. **Chess.com Published-Data API** (`https://www.chess.com/news/view/published-data-api`, Stand `2022-05-10`): Unbegrenzter serieller Zugriff, `429` bei parallelen Calls, `User-Agent` mit Kontakt empfohlen, `ETag`/`gzip` dokumentiert, strenge **Brand Policy** (keine Chess.com-Farben, Figuren, Sounds oder Classification-Glyphs kopieren). Schema-Doku veraltet gegenüber Live-JSON (siehe [docs/API_CONTRACT.md](../docs/API_CONTRACT.md)).
2. **Chess.com Move Classification V2** (`https://support.chess.com/en/articles/8572705-how-are-moves-classified-what-is-a-blunder-or-brilliant-etc`, Stand `2026-12-04`): Rating-abhängiges Expected-Points-Modell (`0–1`), Schwellen `0 / 0–0.02 / 0.02–0.05 / 0.05–0.10 / 0.10–0.20 / >=0.20`, interne Formel unveröffentlicht.
3. **Lichess Accuracy** (`https://lichess.org/page/accuracy`): Offene Formeln (`-0.00368208`, `103.1668 * exp(-0.04354 * diff) - 3.1669`, Volatilitäts- + Harmonisches Mittel) mit direkten Links auf `scalachess`/`lila`.
4. **`python-chess` Engine Docs** (`https://python-chess.readthedocs.io/en/stable/engine.html`, v2.0.0): Async/Sync UCI, `Limit(nodes=..., time=...)`, `Score.wdl(model="sf19", material=...)`, Warnung vor `Score.mate()`-Kollision (`Mate(0)` vs. `MateGiven`), verwaltete Optionen (`UCI_Chess960`, `MultiPV`, `Ponder`), Pflicht zu `board.is_valid()`.
5. **Stockfish Official Docs** (`https://official-stockfish.github.io/docs/`): `+100 cp` = 50 % LTC-Win, TB-Scores `±20000`, `MultiPV=2` kostet `-97.2 Elo` bei fester Zeit (`Useful-data.html`), `position ... moves ...` statt bare FEN, strikter `std::exit(1)` bei ungültiger FEN seit SF19.
