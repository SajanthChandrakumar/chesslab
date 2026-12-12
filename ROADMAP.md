# ChessLab – Entwicklungsroadmap

Die Entwicklung erfolgt strikt phasenweise mit messbaren Abnahmekriterien (GO/NO-GO-Gates). Offene Bewertungsmodelle oder spätere Hardware-Optimierungen blockieren frühere Phasen nicht, sofern die jeweiligen Schnittstellen und Datenmodelle sauber entkoppelt sind.

---

## Phase 0 – Research & Specification *(Status: Abgeschlossen)*

**Ziel:** Belastbare Faktenbasis, validierter API-Vertrag, Quellcode-/Lizenzaudit, Architektur, Datenmodell und Benchmark-Methodik vor der ersten Zeile Produktionscode.

- **Liefergegenstände:**
  - [x] Workspace- & lokale Toolchain-Inspektion
  - [x] Vollständige Live-Verifikation aller 5 offiziellen Chess.com-API-Endpunkte über alle 29 Monatsarchive von `sajanthinio` (1'123 Partien) inkl. HTTP-Header (`ETag`, `Last-Modified`, `Cache-Control`, `304`, `gzip`) via [research/scripts/verify_chesscom_api.py](research/scripts/verify_chesscom_api.py)
  - [x] Quellcode- und Lizenzaudit aller 10 Referenzprojekte (inkl. voller Commit-SHAs, Quelldateien, Funktionen) sowie aller 5 offiziellen Dokumentationen ([research/REFERENCES.md](research/REFERENCES.md))
  - [x] Vergleich der mathematischen Bewertungsmodelle A–E ([research/EVALUATION.md](research/EVALUATION.md))
  - [x] Benchmark- und Validierungsspezifikation ([research/BENCHMARK.md](research/BENCHMARK.md))
  - [x] Vollständige Projektdokumentation (`README.md`, `AGENTS.md`, `ROADMAP.md`, `docs/*`, `research/*`)
  - [x] Verifizierte `.gitignore`, `.env.example` und Verzeichnisstruktur
  - [x] Lokaler Initial-Commit auf `main` nach Secret- & Datenschutzprüfung
- **Abnahmekriterium für Phase 1 (GO/NO-GO):** API-Vertrag empirisch verifiziert, Datenmodell inkl. Fallback-Identitäten und Rohdatentrennung spezifiziert, offene Fragen klar von echten Phase-1-Blockern getrennt.

---

## Phase 1 – Data Acquisition *(Status: Abgeschlossen & empirisch abgenommen)*

**Ziel:** Vollständiger, idempotenter, fehlertoleranter Import aller abgeschlossenen Partien von `sajanthinio` in SQLite (WAL) inkl. inkrementeller Synchronisation.

- **Liefergegenstände:**
  - [x] Python-3.12-Projektsetup (`pyproject.toml`, `requirements.lock`, `.venv`, `python-chess`, `httpx`, `sqlalchemy`, `alembic`, `pytest`, strukturierte Config & JSON-Logging)
  - [x] SQLite-WAL-Datenbank mit Alembic-Migration `0001_phase1` (`players`, `rating_snapshots`, `games`, `moves`, `sync_state`, `import_runs`, `identity_conflicts`)
  - [x] Sequenzieller Chess.com-API-Client (`User-Agent`, `gzip`, `If-None-Match` → `304`, Exponential Backoff + Jitter, `Retry-After`, sichere Redirect-Prüfung, leere Archive)
  - [x] Fehlertoleranter PGN-Parser mit `python-chess`-Stellungsrekonstruktion, 4-/6-Feld-FEN-Normalisierung, Daily-vs-Live- & Post-Increment-Clocks, stabilen Fallback-Identitäten ohne stillschweigendes Mergen und V1-Ausschluss für `daily` & `chess960`
  - [x] Historischer Vollimport, inkrementeller Sync mit konservativer Revalidierung historischer Archive & lokale CLI (`chesslab.cli`)
  - [x] `pytest`-Testsuite (`21` Offline-Tests + `1` expliziter Live-API-Test) mit synthetischen Fixtures
- **Verifizierte Abnahmekriterien (`2026-12-09`):**
  - [x] 100 % der 29 Archive / 1'123 Partien / 70'365 Halbzüge von `sajanthinio` erfolgreich importiert (`0` Parse-Fehler, `0` Konflikte, `1'115` V1-analysefähig)
  - [x] Zweiter Vollimport (`29/29` HTTP `304`, `0` Duplikate) und inkrementeller Sync (`1` HTTP `304`, `28` frisch übersprungen, `0` Duplikate) verifiziert
  - [x] Alle `pytest`-Tests grün; Rohdaten unverändert persistiert; `gitleaks` sauber

---

## Phase 2 – Stockfish Analysis Core *(Status: Abgeschlossen & empirisch gebenchmarkt)*

**Hinweis zum Proxmox-Audit:** Die lokale Stockfish-19-Installation und -Vermessung ist abgeschlossen; der Proxmox-Hardware-Audit bleibt für die finale Produktions-Worker-Dimensionierung vor Phase 6 erforderlich.

**Ziel:** Reproduzierbare, absturzsichere Layer-1-Engine-Pipeline mit persistentem DB-Job-Worker.

- **Liefergegenstände:**
  - [x] Stabile offizielle Stockfish-19-Installation (`/opt/homebrew/bin/stockfish`, SHA-256 `4f75fb47...`, eingebettetes NNUE `nn-1a298aa575a0.nnue`) inkl. UCI-Handshake & Bench
  - [x] Stockfish-UCI-Abstraktion (`backend/chesslab/engine/uci_engine.py`: `Threads=1`, `UCI_ShowWDL=true`, Streaming-Bound-Filterung, Terminal- vs. beanspruchbare Remis-Trennung, PV-Legalitätsprüfung, ehrlicher `stop_reason`, Crash-/Timeout-Recovery)
  - [x] Paired Root Evaluation (`root_free` + `root_played_restricted` via `root_moves`), empirischer Cold-TT-Nachweis (`ucinewgame` 100 % bit-identisch zu `Clear Hash` & frischem Prozess), unveränderte Speicherung negativer Evaluation-Loss-Werte
  - [x] Experimentelle Suchprofile (`quick` 100k / `standard` 500k / `deep` 2M / `validation` 10M) & begrenzte adaptive Eskalation (`max_escalations=2`)
  - [x] Alembic-Migration `0002_phase2` (`engine_fingerprints`, `analysis_runs`, `evaluations`, `position_cache`, `jobs`) unter vollständigem Erhalt der Phase-1-Datenbank
  - [x] Persistenter SQLite-Job-Worker (`N x Threads=1` Prozesspool, atomare Claims, Leases/Heartbeats, Stale-Recovery, Retry-Limits, Graceful Shutdown) & erweiterte CLI
  - [x] `33` Offline-Unit-/Integrationstests (Mock-Engine) + `2` echte Stockfish-19-Integrationstests (`-m stockfish`) + begrenzter empirischer Benchmark
- **Verifizierte Abnahmekriterien (`2026-12-09`):**
  - [x] 100 % bit-identische Cold-TT-Reproduzierbarkeit (`ucinewgame`) unter `Threads=1` / `go nodes`
  - [x] 60.7× Cache-Speedup (`112` Hits), 1.38× 2-Worker-Speedup auf 3 Partien, `0` Time-Caps, `100 %` legale PVs
  - [x] Alle Phase-1- und Phase-2-Tests sowie Stockfish-Integrationstests grün; Phase-1-DB unverändert erhalten

---

## Phase 3 – Classification & Accuracy *(Status: Abgeschlossen & deterministisch verifiziert)*

**Ziel:** Modulare, versionierte, austauschbare Layer-2-Bewertungs- & Accuracy-Engine rein auf gespeicherten Layer-1-Stockfish-Rohdaten (vor der empirischen Modellauswahl in Phase 4).

- **Liefergegenstände:**
  - [x] Austauschbare, versionierte Modelle (`model_a_cpl@v1`, `model_b_lichess@v1`, `model_c_wdl@v1`, `model_d_hybrid@v1`, `model_d_hybrid_lichess15@v1`) mit deterministischem `config_fingerprint` rein auf gespeicherten `evaluations`
  - [x] Vollständige, versionierte Mate-Transition-Matrix (`mate_matrix_v1`) über alle 11 Übergänge inkl. tatsächlich ausgeführtem Matt in 1 (ohne synthetische CP in Rohdaten)
  - [x] Konservative, getrennt gespeicherte Special Move Detection (`brilliant_candidate`, `great_candidate`, `sacrifice`, `only_good_move`, `only_legal_move`, `missed_win`, `missed_mate`, `allows_mate`, `book_move`, `uncertain`) inkl. legaler Brett-/PV-Prüfung, Book-Blunder-Guard und expliziter `determinability`-Metadaten
  - [x] Diskrete Qualitäts- & Unsicherheitslogik (`ok | uncertain | insufficient_data`, keine unkalibrierten Confidence-Zahlen, optionales Follow-up-Job-Enqueueing)
  - [x] 4 Game-Level-Accuracy-Aggregationen (`arithmetic`, `harmonic`, `lichess_volatility`, `chesslab_experimental`) getrennt für Weiss & Schwarz inkl. Abdeckung, Mindestzugzahl und Ausschlusszählern
  - [x] Alembic-Migration `0003_phase3` (`classification_runs`, `classifications`, `game_accuracies`), 7 neue CLI-Befehle, `62` Offline-Tests + `2` Stockfish-Tests + begrenzter 5-Partien-Modellvergleich (107 Halbzüge)
- **Verifizierte Abnahmekriterien (`2026-12-12`):**
  - [x] Idempotente Neuklassifizierung unter mehreren Modellen & Konfigurationen ohne Stockfish-Aufruf und ohne Mutation von Layer-1-Daten
  - [x] 100 % der Schwellen-, Symmetrie-, Mate-Matrix-, Special-Move-, Book-Guard-, Negative-Loss-, Unsicherheits- & Migrations-Tests grün
  - [x] Alle Phase-1- und Phase-2-Regressionstests grün; `gitleaks` sauber; vollständige Layer-3-Coaching-Detektoren bleiben Phase 4/7 vorbehalten

---

## Phase 4 – Benchmark & Validation *(Status: Abgeschlossen & auf unabhängigem Hold-out validiert)*

**Ziel:** Empirische Auswahl und Kalibrierung des produktiven Bewertungsmodells (`PRODUCTION_CONFIG_V1`) und der Suchbudgets anhand strikt getrennter Daten.

- **Liefergegenstände:**
  - [x] Reproduzierbares, anti-leakage-geprüftes Benchmark-Manifest (`benchmarks/manifests/dataset_v1_manifest.json`, `seed=20261212`, `90` Kalibrierung / `60` Hold-out, `0` Game-ID-/Exploratory-/Critical-EPD-Overlap) + `17` kuratierte Sonderfall-Teststellungen + gepinntes `CC0-1.0`-Eröffnungs-Fixture
  - [x] 3 Validierungsebenen: (A) Stratifiziertes 10M-Nodes-Validation-Oracle (`24` Positionen inkl. `10` quiet), (B) 5-Modell-Vergleich + kuratierte Stellungen (`17/17 = 100 %`), (C) Accuracy- & Harmonic-Floor-Kalibrierung (`1.0 / 5.0 / 10.0`)
  - [x] 15-Partien-Kalibrierungs-Pilot (`578` Halbzüge), eingefrorene `PRODUCTION_CONFIG_V1` (`backend/chesslab/evaluation/production_v1.py`) & unabhängiger 15-Partien-Hold-out-Test (`663` Halbzüge, `30` Chess.com-Referenzwerte, 95%-Partie-Bootstrap-CIs)
  - [x] Verbindliche Modellentscheidung dokumentiert als **ADR-013** in [docs/DECISIONS.md](docs/DECISIONS.md)
- **Verifizierte Abnahmekriterien (`2026-12-12`):**
  - [x] Hold-out Blunder Precision `94.2 %` (`>= 90 %`), Blunder Recall `95.6 %` (`>= 95 %`), Uncertain `0.75 %` (`< 5 %`), Legale PVs `100 %`, Matt- & Sonderfall-Fixtures `17/17 (100 %)`
  - [x] Keine Data Leakage zwischen Kalibrierung und Hold-out; Accuracy MAE vs. Chess.com (`7.02 pp` mit `harmonic_floor=10.0`, Bias `+0.60 pp`) ehrlich als über dem `5.0 pp`-Ziel ausgewiesen (`frozen_v1_experimental_accuracy`)

---

## Phase 5 – Game Review *(Status: Abgeschlossen & im Browser abgenommen)*

**Ziel:** Verständliche, schnelle, selbst gehostete Game-Review-Oberfläche (React + TypeScript + FastAPI).

- **Liefergegenstände:**
  - [x] Versionierte FastAPI-REST-API (`/api/v1`: Health, Overview, Rating-Verlauf, paginierte & gefilterte Partiehistorie, vollständige Game Review mit `eval_before`/`eval_after`-Trennung & deterministischen Erklärungen, nicht-blockierende Analyse-/Bulk-/Deep-Analyse-Jobs, Retry & Sync)
  - [x] React-19-/TypeScript-/Vite-Frontend (`OverviewPage`, `GamesPage`, `GameReviewPage`, `JobsPage`) mit eigenem Clean-Room SVG-Schachbrett (`chess.js` `BSD-2-Clause`), EvalBar, interaktivem Evaluationsgraph, abspielbaren Engine-Varianten, Blunder-/Mistake-Sprüngen, Zeitmanagement und kontrolliertem Job-Polling
  - [x] Lokales Startskript (`scripts/dev.sh`), `74` Backend-Tests (`pytest`), `6` Frontend-Tests (`vitest`), `vite build` und echte End-to-End-Browser-Abnahme (Desktop `1440×900` + Mobile `390×844` + Screenshots, 0 Console-/Network-Errors)
- **Verifizierte Abnahmekriterien (`2026-12-12`):**
  - [x] End-to-End-Review einer realen `sajanthinio`-Partie (`#953`) lokal gegen `data/chesslab.db` inkl. Zugnavigation, Blunder-Sprung, Brettdrehung, Engine-Variante & Rückkehr zur Originalpartie
  - [x] Konsistente Weiss-/Schwarz-Perspektive über Brett, Balken, Graph und evidenzbasierte Erklärung; fehlende Engine-Daten werden als `n/a`/Lücke statt `0.00` dargestellt

---

## Phase 6 – Proxmox Deployment

**Voraussetzung:** Dokumentierte Proxmox-Hardware-Spezifikation und abgeschlossene Ressourcen-Messung aus Phase 4.

**Ziel:** Stabiler, automatisierter Dauerbetrieb auf dem eigenen Proxmox-Homeserver.

- **Liefergegenstände:**
  - Docker Compose (`api`, `worker`, `frontend`/Reverse-Proxy) mit strikten CPU-/RAM-Limits
  - Automatischer periodischer Sync + Analyse-Job-Pipeline für neue abgeschlossene Partien
  - Automatisiertes WAL-sicheres SQLite-Backup (`VACUUM INTO` / `.backup`) inkl. getestetem Restore-Verfahren
  - Healthchecks, strukturiertes Logging, Monitoring und sicherer Zugriff (LAN / VPN / Reverse-Proxy)
- **Abnahmekriterien:**
  - Erfolgreicher Backup-&-Restore-Drill ohne Datenverlust
  - 7 Tage stabiler automatischer Sync- und Analysebetrieb im Ressourcenlimit

---

## Phase 7 – Personal Improvement

**Ziel:** Messbare Verbesserung von `sajanthinio` in Richtung 1000 Elo in Bullet, Blitz und Rapid.

- **Liefergegenstände:**
  - Auswertung wiederkehrender persönlicher Fehlermuster (gefiltert nach entschiedenen vs. unentschiedenen Stellungen, Zeitdruck, Spielphase, Eröffnung und Spielsession)
  - Automatische Generierung persönlicher Trainingsaufgaben aus eigenen Fehlern & verpassten Chancen
  - Spaced-Repetition-Trainingsmodus (mit Live-Verifikation alternativer Züge)
  - Empirische Untersuchung der 5 persönlichen Forschungsfragen (u. a. Blitz-Drop 858 → 471, Modus-Unterschiede, Zeitdruck/Session-Einfluss, erwarteter Punktverlust je Fehlertyp, Wirksamkeitsmessung der Trainingsmassnahmen)
- **Abnahmekriterien:**
  - Nachvollziehbare Kohorten-/Verlaufsmetrik der Fehlerrate vor und nach gezieltem Training
  - Reproduzierbare Beantwortung der persönlichen Forschungsfragen auf realen Analysedaten
