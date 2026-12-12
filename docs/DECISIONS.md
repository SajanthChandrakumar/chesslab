# ChessLab – Architektur-Entscheidungsprotokoll (ADRs)

Dieses Protokoll trennt strikt zwischen **bestätigten Fakten**, **getroffenen Baseline-Entscheidungen** und **expliziten Revisionsbedingungen**. Jede Baseline-Entscheidung bleibt empirisch überprüfbar.

---

## ADR-001: Modularer Monolith mit SQLite (WAL) und DB-basiertem Job Worker
- **Status:** Akzeptiert (Baseline)
- **Kontext:** ChessLab ist eine selbst gehostete Einzelnutzer-Plattform auf einem Proxmox-Homeserver. Betriebsaufwand und Fehlerquellen sollen minimal bleiben, während Langläufer (Sync, Stockfish-Analyse) zuverlässig und absturzsicher persistiert werden müssen.
- **Entscheidung:** Modularer Python-Monolith (FastAPI + SQLAlchemy + Alembic + SQLite WAL + persistenter DB-Job-Worker in `jobs`). **Kein** Kubernetes, **kein** Redis, **keine** Microservices.
- **Konsequenzen:** Sehr geringer RAM-/Betriebs-Overhead; erfordert strikte Disziplin bei SQLite-Schreibtransaktionen (`BEGIN IMMEDIATE`, `busy_timeout = 5000`, keine offenen Transaktionen während HTTP/Stockfish-Calls).
- **Revisionsbedingung:** Wechsel auf PostgreSQL nur, falls nachweislich unlösbare Schreibkonflikte trotz kurzer Batch-Transaktionen auftreten.

---

## ADR-002: Lizenz- & Clean-Room-Strategie
- **Status:** Akzeptiert
- **Bestätigte Fakten:**
  - `niklasf/python-chess` steht unter **`GPL-3.0-or-later`**.
  - `official-stockfish/Stockfish` steht unter **`GPL-3.0-or-later`** (Nutzung als externer UCI-Subprozess).
  - `TxClaudes/chess`, `Ginzoh/chess-review` und `cooperbuilds/chess-game-analyzer` haben **keine Lizenz** (All Rights Reserved).
  - `lichess-org/lila` und `GuillaumeSD/Chesskit` stehen unter **`AGPL-3.0`**.
  - `StephanAkkerman/chess-game-analyzer` und `DanielTomaro13/ChessAnalysis` (Code ohne SF10-Binary) stehen unter **`MIT`**.
  - `T-Julsgaard/Chess-Review` (Code ohne kommerzielle Audio-MP3s) und `henrikamnas/chess-analyzer` stehen unter **`GPL-3.0`**.
  - Chess.com API Policy schützt Chess.com-Markenassets (Farbpaletten, Figuren, Sounds, Glyphs).
- **Entscheidung:**
  1. ChessLab bleibt vorerst ein **privates, selbst gehostetes Projekt** ohne öffentlichen Release und ohne finale öffentliche Lizenz.
  2. Eine spätere **GPL-3.0-kompatible** Veröffentlichung wird bewusst offengehalten.
  3. **Absolutes Kopierverbot** für unlizenzierte und AGPL-3.0-Repositories; nur konzeptionelle Inspiration und Clean-Room-Implementierung.
  4. Jede Übernahme zulässiger MIT-/GPL-3.0-/CC0-Bestandteile wird mit exakter Quelle, Lizenz und Commit-SHA dokumentiert.
  5. Ausschliesslich eigene oder frei lizenzierte UI-Assets (keine Chess.com-Glyphs/Sounds).

---

## ADR-003: Python 3.12 als initiale Ziel-Runtime
- **Status:** Akzeptiert
- **Bestätigte Fakten:** Lokal auf dem Entwicklungs-Mac ist `python3` auf eine Vorabversion (`3.14.0a7`) verlinkt, während `/opt/homebrew/bin/python3.12` (`3.12.13`) und `python3.13` stabil installiert sind.
- **Entscheidung:** Pinning auf **Python 3.12** als initiale Zielversion für lokale Entwicklung, CI und Docker-Images, um volle Wheel-Kompatibilität für FastAPI, SQLAlchemy, Alembic, `httpx` und `python-chess` sicherzustellen.

---

## ADR-004: Kanonische Chess.com-Ingestion via JSON `/games/YYYY/MM` & PGN-Stellungsrekonstruktion
- **Status:** Akzeptiert (empirisch verifiziert am `2026-12-09`)
- **Bestätigte Fakten (aus 29 Archiven / 1'123 Partien von `sajanthinio`):**
  - `/games/YYYY/MM/pgn` ist rückwärts sortiert, unkomprimiert (`gzip` fehlt) und verliert `uuid`, `accuracies`, `rated`, `tcn`, `time_class`, `rules`, `end_time`, `start_time`.
  - `If-None-Match` (`ETag`) liefert `304 Not Modified` (6/6), während `If-Modified-Since` wegen nicht-standardkonformem `Last-Modified` stets `200` liefert (6/6).
  - Historische Live-`fen`-Felder weisen eine Schema-Drift von 4-Feld- auf 6-Feld-FENs zwischen `2025-03-25` und `2025-04-07` auf; Stockfish 19 terminiert bei ungültigen FENs hart (`std::exit(1)`).
  - `[%clk]` bedeutet bei Daily **verbrauchte Zeit**, bei Live **verbleibende Restzeit (post-increment)**.
  - Gelöschte Gegner (`x-...`) führen zu falschen Benutzernamen in `[Termination]`.
- **Entscheidung:**
  1. Kanonische Datenquelle ist `/games/{YYYY}/{MM}` (JSON) mit `Accept-Encoding: gzip` und `If-None-Match` (`ETag`).
  2. Reguläre Brettstellungen werden **stets** aus `initial_setup` und den PGN-Zügen rekonstruiert (`python-chess`), nicht allein aus dem `fen`-Feld.
  3. Resultate und Spielidentitäten stammen primär aus strukturierten JSON-Feldern (`uuid`, `white.result`, `black.result`) mit deterministischer Fallback-Kette (`uuid` → `url` → `pgn_hash`).
  4. `raw_json` und `raw_pgn` werden unverändert gespeichert.

---

## ADR-005: Scope-Beschränkung der Analysis Engine V1
- **Status:** Akzeptiert
- **Bestätigte Fakten:** Der Account `sajanthinio` enthält `1'123` Partien: `1'116` Live-Partien (`547` Blitz, `355` Bullet, `214` Rapid — davon `1` `chess960`-Partie und `1'115` Standard-Schach-Live-Partien) sowie `7` Daily-Partien.
- **Entscheidung:** Die Analysis Engine V1 analysiert **ausschliesslich abgeschlossene Standard-Schachpartien (`rules == "chess"`) in `bullet`, `blitz` und `rapid`** (`analysis_eligible = 1`). `daily`-Partien und Varianten (wie `chess960`) werden vollständig importiert, aber mit `analysis_eligible = 0` und explizitem `ineligible_reason` markiert.
- **Revisionsbedingung:** Erweiterung auf `daily` oder `chess960` erst nach dedizierter Clock-Semantik bzw. `UCI_Chess960`-Validierung in einer späteren Version.

---

## ADR-006: Single-Thread-Stockfish-Prozesspool, `UCI_ShowWDL` & Engine-/NNUE-Pinning
- **Status:** Akzeptiert (Baseline; Parallelitätsgrad & Budgets empirisch in Phase 2/4 zu prüfen)
- **Bestätigte Fakten:**
  - `official-stockfish/Stockfish` (`feb944e2`) ist bei `Threads > 1` (Lazy SMP) durch 4 Quellcode-Mechanismen nicht-deterministisch.
  - Seit SF17 wurde `NormalizeToPawnValue` entfernt; die CP-Skala verschiebt sich zwischen SF-Major-Releases (`Ginzoh` mass ~1.3x CP-Inflation SF18→SF19). Auch Stockfishs `UCI_ShowWDL`-Metrik ist versionsabhängig (kalibriert je SF-Version) und löst CP-Skalierungsunterschiede nicht automatisch vollständig — die empirische Bewertung beider Signale bleibt Gegenstand der Phase-4-Benchmarks.
- **Entscheidung:**
  1. Prozesspool aus **N× Single-Thread-Stockfish-Prozessen (`Threads = 1`)** über UCI-Subprozesse (`python-chess`).
  2. `UCI_ShowWDL = true` standardmässig aktivieren.
  3. Vollständige Engine-Reproduzierbarkeitsmetadaten in `analysis_runs` und `position_cache` speichern (`engine_binary_sha256`, `nnue_sha256`, `platform_arch`, `hash_mb`, `threads`, `node_budget`, `movetime_cap_ms`, `stop_reason`).
  4. Suchsteuerung über `go nodes N` mit Sicherheits-`movetime`-Cap (`stop_reason = 'movetime_cap'` explizit markiert; keine Deterministik-Behauptung ohne bestandene Tests).

---

## ADR-007: Paired Root Evaluation, Cold-TT & vollständige Partiehistorie
- **Status:** Akzeptiert (Baseline; Performance-Trade-off in Phase 2/4 empirisch zu prüfen)
- **Kontext:** Die isolierte Bewertung `eval(pos_before)` vs. `-eval(pos_after)` erzeugt 1-Ply-Horizontversatz und Phantom-Genauigkeitsschwankungen; statische `position fen`-Aufrufe machen Stockfish blind für dreifache Stellungswiederholung.
- **Entscheidung:**
  1. Jede Engine-Suche erhält die **vollständige Zughistorie** (`position startpos/fen ... moves ...`).
  2. Bei nicht-besten (und kritischen) Zügen wird der tatsächlich gespielte Zug über **`searchmoves <played>` aus derselben Ausgangsstellung** unter gleichem Knotenbudget wie der beste Zug geprüft (**Paired Root Evaluation**, konzeptionell inspiriert durch `T-Julsgaard/Chess-Review`).
  3. Für reproduzierbare Paired-Root- und Validation-Läufe gilt definierte **Cold-TT-Semantik** (`ucinewgame` + `isready`; Notwendigkeit von zusätzlichem `Clear Hash` wird in Phase 2 empirisch gemessen).
  4. Terminalstellungen werden vor Stockfish abgefangen; `lowerbound`/`upperbound`-Zeilen verworfen.

---

## ADR-008: Unverfälschte Roh-Evaluation-Deltas & 4-Ebenen-Trennung der Bewertung
- **Status:** Akzeptiert
- **Entscheidung:**
  1. Layer 1 speichert unveränderte Engine-Rohwerte (`score_cp`, `score_mate`, `wdl_win/draw/loss`).
  2. Layer 2 speichert vorzeichenbehaftete Roh-Verluste (`raw_cp_loss`, `raw_expected_score_loss`) **unverändert** (negative Werte werden niemals stillschweigend auf `0` genullt, sondern über `is_negative_loss` sichtbar gehalten; `clamped_*` wird als abgeleitete Spalte daneben gespeichert).
  3. Objektive Engine-Bewertung, Engine-WDL, Expected Score und praktische menschliche Erfolgschancen werden konzeptionell und datenmodellseitig strikt getrennt.
  4. Die Wahl des finalen Bewertungsmodells (A–E) erfolgt **ausschliesslich** empirisch in Phase 4 anhand vorab definierter Benchmark-Abnahmekriterien ([research/BENCHMARK.md](../research/BENCHMARK.md)).

---

## ADR-009: Konservative ETag-Revalidierung, Transaktions-Atomarität & explizite Konfliktprotokollierung (Phase 1)
- **Status:** Akzeptiert & implementiert (`0001_phase1`)
- **Kontext:** Historische Chess.com-Monatsarchive können sich nachträglich ändern (z. B. neu berechnete `accuracies` oder anonymisierte Gegner-Handles); abgebrochene Imports oder lokale Datenlücken dürfen nicht durch HTTP `304` verdeckt werden; kollidierende UUID-/URL-/Fallback-Identitäten dürfen nicht stillschweigend zusammengeführt werden.
- **Entscheidung:**
  1. Pro Monatsarchiv werden alle Partien, Halbzüge und der zugehörige `sync_state.etag` in **derselben atomaren `BEGIN IMMEDIATE`-Transaktion** festgeschrieben.
  2. Vor jedem `If-None-Match` wird die lokale Vollständigkeit (Partien + Halbzüge) geprüft.
  3. Vergangene Monate werden konservativ per TTL (`24 h` für letzte 3 Monate, `7 d` für ältere Monate) per `If-None-Match` revalidiert, statt dauerhaft als unveränderlich zu gelten.
  4. Identitätskonflikte werden in `identity_conflicts` protokolliert und übersprungen; fehlende UUID+URL nutzen einen zusammengesetzten Fallback-Schlüssel (`composite_fallback`), niemals einen blossen PGN-Hash.

---

## ADR-010: Stockfish-19-Streaming-Abstraktion, Cold-TT (`ucinewgame`) & normalisierte Engine-Fingerprints (Phase 2)
- **Status:** Akzeptiert & empirisch verifiziert (`0002_phase2`, `2026-12-09`)
- **Bestätigte empirische Fakten (Stockfish 19, Apple M5 `Darwin-arm64`, `nn-1a298aa575a0.nnue`):**
  - Cold-TT-Experiment (3 Positionen × 3 Wiederholungen, `Threads=1`, `100k` Nodes): `ucinewgame` (100 % bit-identisch, Median `400 ms`), `clear_hash` (100 %, `433 ms`), `ucinewgame_and_clear_hash` (100 %, `432 ms`), frischer OS-Prozess (100 %, 3/3 exakt identisch zu `ucinewgame`).
  - `python-chess` `analyse()` liefert nur die allerletzte UCI-`info`-Zeile, die unter `go nodes` eine Aspiration-Window-Bound-Zeile (`lowerbound`/`upperbound`) sein kann oder leicht unter dem Knotenbudget liegt.
- **Entscheidung:**
  1. `ucinewgame` wird als Standard-Cold-TT-Strategie genutzt (100 % bit-identisch zu `Clear Hash` und frischem Prozess bei ~8 % geringerem Overhead).
  2. `StockfishEngine.analyze_position` nutzt Streaming via `engine.analysis(...)`, bevorzugt stets exakte (nicht-geboundete) Zeilen je MultiPV-Rang, markiert reine Bound-Fallbacks explizit (`is_lowerbound`/`is_upperbound`) und verfolgt `max_nodes_seen` für ehrliche `stop_reason`-Ableitung (`inferred` vs. `exact` bei Terminalstellungen).
  3. Engine-Metadaten werden in `engine_fingerprints` normalisiert; freie (`root_free`), eingeschränkte (`root_played_restricted`) und eskalierte (`adaptive_root_*`) Suchen werden getrennt gespeichert und über `position_cache` strikt getrennt gecacht.
  4. Vorläufige empfohlene lokale Suchkonfiguration bis zum Phase-4-Benchmark: `quick` (`100k` Nodes) + Paired Root + selektive adaptive Eskalation auf kritische Züge (`max_escalations=2`).

---

## ADR-011: Phase 3 – Modulare, versionierte Layer-2-Klassifizierungs- & Accuracy-Architektur

- **Datum:** 2026-12-12
- **Status:** Implementiert (experimentelle Baseline für Phase-4-Benchmark)
- **Kontext:** Layer-2-Zugklassifizierung, Sondermerkmale, Qualitätskontrolle und Partie-Accuracy müssen vollständig von Layer-1-Stockfish-Rohdaten entkoppelt, ohne erneuten Stockfish-Aufruf wiederholbar und für den empirischen Modellvergleich in Phase 4 austauschbar sein.
- **Entscheidung:**
  1. **Austauschbare Bewertungsmodelle (Clean-Room):** Implementierung von 4 Modellen (`model_a_cpl@v1`, `model_b_lichess@v1`, `model_c_wdl@v1`, `model_d_hybrid@v1` + `model_d_hybrid_lichess15@v1` zum 15%- vs. 20%-Blunder-Vergleich) mit kanonischem SHA-256-`config_fingerprint`. Keine Codeübernahme aus AGPL- oder unlizenzierten Projekten.
  2. **Explizite Mate-Transition-Matrix (`mate_matrix_v1`):** Alle 11 Übergänge (inkl. tatsächlich ausgeführtem Matt in 1 als `terminal_win`) werden ohne synthetische CP-Werte in Layer-1-Rohdaten behandelt.
  3. **Strikte Trennung von Grundqualität & Sondermerkmalen:** `basic_quality` (`best`..`blunder`, `forced`, `uncertain`, `insufficient_data`) und 10 Sonderflags (`brilliant_candidate`, `great_candidate`, `sacrifice`, `only_good_move`, `only_legal_move`, `missed_win`, `missed_mate`, `allows_mate`, `book_move`, `uncertain`) werden getrennt gespeichert; fehlende MultiPV- oder Eröffnungsbuch-Daten werden als `not_determinable_*` ausgewiesen statt erfunden. `missed_win` und `blunder` können gleichzeitig auftreten; `book_move` unterliegt einem strengen Book-Blunder-Guard (`< 5.0 pp`).
  4. **Diskrete Unsicherheits-Verdicts:** Keine unkalibrierten numerischen Confidence-Wahrscheinlichkeiten; nur `ok | uncertain | insufficient_data` mit expliziten Gründen (`incompatible_engine_fingerprints`, `mismatched_search_budgets`, `bound_score`, `time_capped_search`, `root_contradiction`, `negative_eval_loss_spike`, `cross_profile_instability`, fehlende Engine-Daten).
  5. **4 Accuracy-Aggregationen & Abdeckungszwang:** `arithmetic`, `harmonic` (Floor `1.0`), `lichess_volatility` (50/50 Volatilitäts- & Harmonisches Mittel) und `chesslab_experimental` (70/30) getrennt für Weiss & Schwarz inkl. expliziter Ausschlusszähler, `coverage_pct`, `is_complete_game` und `meets_min_moves`.
  6. **Persistenz (`0003_phase3`):** `classification_runs`, `classifications`, `game_accuracies` mit Idempotenz über `(analysis_run_id, model_name, model_version, config_fingerprint)` und 100 % unveränderten Layer-1-Zeilen.
  7. **Preflight-Präzisierung Cold-TT:** Die in Phase 2 berichtete 100 %-Cold-TT-Reproduzierbarkeit bezog sich auf exakt 5 Stellungen × 3 Wiederholungen über die 5 semantischen Felder `(best_move_uci, raw_score_cp, raw_score_mate, nodes, depth)` unter Ausschluss von `wall_time_ms`/`nps` und stellt keine allgemeine Qualitätsgarantie dar.

---

## ADR-012: Vorläufige Proxmox-Zielkonfiguration auf HP ProDesk 400 G5 MT

- **Datum:** 2026-12-12
- **Status:** Vorgeschlagen / Vorläufig (gültig als Planungs-Baseline bis zum empirischen Ziel-VM-Audit vor Phase 6)
- **Kontext:** Die Proxmox-Homeserver-Hardware ist nun als **HP ProDesk 400 G5 MT** (`Intel Core i5-8500`, 6C/6T, AVX2, `16 GB` DDR4 RAM mit Upgrade-Option auf `32 GB`, `256 GB` SSD + `1 TB` HDD) identifiziert. Auf dem Host sollen langfristig **ChessLab**, **Polar** und ggf. **Jarvis** gemeinsam betrieben werden.
- **Entscheidung (vorläufig, nicht final produktionsvalidiert):**
  1. **Isolation:** Dedizierte Linux-VM mit Docker Compose (kein Vermischen mit Polar/Jarvis).
  2. **Vorläufige VM-Dimensionierung:** `4` vCPUs, `4 GB` RAM, `40 GB` SSD-Speicher, konfigurierbare CPU- und RAM-Limits auf VM- und Container-Ebene.
  3. **Vorläufige Stockfish-Konfiguration:** `3` parallele Stockfish-19-Prozesse (`x86-64-avx2`-Build, `Threads = 1`, `Hash = 64 MB` pro Prozess), sodass innerhalb der VM `1` vCPU für OS/API/SQLite frei bleibt und auf dem 6-Kern-Host Headroom für Polar/Proxmox bestehen bleibt.
  4. **Storage-Trennung:** SQLite-WAL-Datenbank auf der SSD; WAL-sichere Backups (`VACUUM INTO` / `.backup`) auf der zusätzlichen `1 TB` HDD.
- **Offene Verifikation vor Produktivbetrieb (Phase 6):** Tatsächliche Proxmox-Host-Auslastung unter Co-Tenancy, in der Ziel-VM effektiv durchgereichte CPU-Flags (Proxmox CPU-Typ `host` für `avx2`), und empirische Stockfish-19-NPS-/Skalierungsmessung innerhalb der Ziel-VM. Kein produktives Deployment vor Phase 6.

---

## ADR-013: Phase 4 – Empirische Auswahl der ChessLab Production Evaluation Configuration V1 (`chesslab_prod_eval_v1`)

- **Datum:** 2026-12-12
- **Status:** Eingefroren (`frozen_v1_experimental_accuracy`)
- **Kontext:** Auswahl des produktiven V1-Bewertungsmodells und Suchprofils auf Basis des reproduzierbaren, anti-leakage-geprüften Benchmark-Datensatzes (`benchmarks/manifests/dataset_v1_manifest.json`, `manifest_sha256=4c2e167e...`, `90` Kalibrierung / `60` Hold-out, `0` Game-ID-Overlap, `0` Exploratory-in-Hold-out, `0` Critical-EPD-Overlap), eines 15-Partien-Kalibrierungs-Pilots (`578` Halbzüge), eines stratifizierten 10M-Nodes-Validation-Oracles (`24` Positionen inkl. `10` quiet), `17` kuratierter Sonderfall-Stellungen und eines unabhängigen 15-Partien-Hold-out-Tests (`663` Halbzüge, `30` Chess.com-Referenzwerte).
- **Entscheidung (`backend/chesslab/evaluation/production_v1.py`):**
  1. **Engine & Suchprofil:** Stockfish 19 (`Threads=1`, `Hash=64 MB`, `UCI_ShowWDL=true`, `ucinewgame`, Paired Root), Basisprofil `quick` (`100k` Nodes) + selektive instabilitätsgetriebene Eskalation auf `standard` (`500k` Nodes, MultiPV=2, `max_escalations=1`) nur bei echten Instabilitäten (`root_contradiction`, `bound_score`, `time_capped`, `negative_eval_loss`, `mate_transition`, `depth < 10`) — keine blinde Eskalation auf jeden 150cp-Blunder (spart ~10× Rechenzeit gegenüber pauschaler Blunder-Eskalation bei `91.7 %` Equivalent-or-Best vs. 10M-Oracle).
  2. **Move-Classification-Modell:** `model_d_hybrid@v1` (Lichess Win% mit `±1000 cp` Clamp + Chess.com-inspirierte Schwellen `<2 / <5 / <10 / <20 / >=20 pp` + Sättigungs-CP-Guard `250/500 cp`, der auf nur `3/578` Pilot-Zügen bei echten 389–821cp-Verlusten auslöste). Auf dem unabhängigen Hold-out: höchstes Macro-F1 (`0.7288`), **Blunder Precision `94.2 %`** (Ziel `>= 90 %` erreicht), **Blunder Recall `95.6 %`** (Ziel `>= 95 %` erreicht), **Uncertain `0.75 %`** (Ziel `< 5 %` erreicht), `100 %` legale PVs und `17/17 (100 %)` kuratierte Sonderfälle.
  3. **Accuracy-Aggregation (experimentell):** Primär `harmonic` mit `harmonic_floor = 10.0` (Hold-out `MAE = 7.02 pp`, `RMSE = 8.62 pp`, nahezu verzerrungsfreier `Bias = +0.60 pp`), sekundär `lichess_volatility` (`floor = 5.0`, `MAE = 6.92 pp`, `Bias = +4.84 pp`). Das Ziel `Accuracy MAE <= 5.0 pp` gegen Chess.com wird gesamt bewusst **nicht** durch Overfitting erzwungen und ehrlich als nicht erreicht ausgewiesen.
  4. **Mindestabdeckung:** `coverage_pct >= 95.0 %`, `min_evaluable_moves = 3` je Spieler.
- **Präzisierung (Phase-5-Preflight):** Der bisherige Benchmark umfasst `15` Pilot- und `15` Hold-out-Partien aus dem vorgesehenen `150`-Partien-Manifest. Blunder Precision/Recall messen primär die Klassifizierungsübereinstimmung zwischen `100k` und `500k` (keine unabhängig bestätigte Chess.com-Genauigkeit); die Accuracy bleibt experimentell; die allgemeine Brilliant-Precision ist aufgrund der kleinen Suite noch nicht belastbar. Die `25` in der `638`-Kern-Konfusionsmatrix fehlenden Hold-out-Halbzüge schlüsseln sich exakt auf in `6` deterministische `forced`-Züge, `5` `uncertain`-Züge unter `quick` und `14` `uncertain`-Züge unter `standard`. Der vollständige adaptive Produktionspfad (`PRODUCTION_CONFIG_V1.build_adaptive_config()`) wurde zusätzlich E2E auf Kalibrierungspartie `#953` (`21/21` Plies, `3` instabilitätsgetriebene Eskalationen, `2.67 s`, `0` Uncertain, `100 %` Coverage) verifiziert.

---

## ADR-014: Phase 5 – Game Review Interface, FastAPI `/api/v1` & minimale Frontend-Bibliotheksauswahl

- **Datum:** 2026-12-12
- **Status:** Implementiert & im Browser abgenommen (lokal; bereit für Phase 6)
- **Kontext:** Erstellung der ersten vollständig benutzbaren lokalen ChessLab-Webanwendung (Overview Dashboard, Partiehistorie, Game Review, Analyseverwaltung) ohne direkte DB-Anbindung im Frontend, ohne blockierende Stockfish-Aufrufe in HTTP-Requests und ohne proprietäre Chess.com-Assets/Symbole.
- **Entscheidung:**
  1. **Backend (`backend/chesslab/api/`):** FastAPI (`MIT`) + Uvicorn (`BSD-3-Clause`) unter `/api/v1` mit strikt typisierten Pydantic-v2-Schemas, serverseitiger Pagination/Filterung, lokal beschränktem CORS (`CHESSLAB_CORS_ORIGINS`), nicht-blockierender Job-Queue-Anbindung (`POST /games/{id}/analyze`, `/analyze-bulk` max. 20, `/plies/{ply}/deep-analyze`), klarer Trennung von `eval_before` (Free Root vor dem Zug) und `eval_after` (Played nach dem Zug) sowie rein deterministischen, evidenzbasierten Erklärungen (0 LLM-API).
  2. **Frontend (`frontend/`):** React 19 (`MIT`), TypeScript (`Apache-2.0`), Vite (`MIT`), `react-router-dom` (`MIT`), `chess.js` (`BSD-2-Clause` für isolierte Varianten-Wiedergabe, Rochaden, En passant, Umwandlungen ohne Mutation der gespeicherten Originalpartie).
  3. **Eigene Clean-Room SVG-Komponenten (`ChessBoard.tsx`, `EvalBar.tsx`, `EvalGraph.tsx`, `RatingChart.tsx`):** Bewusster Verzicht auf schwere Drittanbieter-Board-/Chart-Wrappers mit React-18-Peer-Konflikten oder proprietären Figurenassets. Volle Kontrolle über fehlende Engine-Daten (explizite `n/a`-Anzeige & Graph-Lücken statt `0.00`), Matt-Darstellung (`M3`/`-M2`), Brettrotation und eigene ChessLab-Farbpalette.
  4. **Lokaler Betrieb & Proxmox-Kompatibilität:** Launcher `scripts/dev.sh` ohne hartcodierte macOS- oder Stockfish-Pfade (`STOCKFISH_PATH` / `DATABASE_URL` über `.env`); Frontend spricht ausschliesslich `/api/v1` (via Vite-Proxy lokal bzw. Reverse-Proxy in Phase 6).
