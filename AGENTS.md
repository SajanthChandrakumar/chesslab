# AGENTS.md – Verbindliche Regeln für Entwicklung & KI-Agenten

Diese Datei definiert verbindliche Arbeits-, Qualitäts-, Lizenz- und Sicherheitsregeln für jede Weiterentwicklung von **ChessLab**.

---

## 1. Epistemische Disziplin & Evidenzpflicht

- **Fakten, Hypothesen, Entscheidungen und offene Fragen strikt trennen.** Keine ungetesteten Annahmen als Tatsache formulieren.
- **Keine Qualitäts- oder Performance-Behauptungen ohne Messergebnisse.** Insbesondere:
  - Keine behauptete Deterministik ohne bestandene Reproduzierbarkeitstests (z. B. wiederholter Cold-TT-Lauf).
  - Keine Modellwahl (Bewertungsformel, Schwellenwerte, Suchbudgets) nach Bauchgefühl — Auswahl erfolgt empirisch anhand des Benchmarks in [research/BENCHMARK.md](research/BENCHMARK.md).
  - Keine festen Proxmox-Performance-Annahmen vor dem Hardware-Audit.
- **Keine halluzinierten Coaching-Erklärungen.** Jede erkannte Fehlerursache (Layer 3) muss durch die konkrete Stellung oder eine vollständig legale Zugvariante belegbar sein.
- **Unzugängliche oder nicht getestete Eigenschaften explizit als unbestätigt markieren** (z. B. HTTP-429-Verhalten der Chess.com-API, solange es nicht provoziert wurde).

---

## 2. Phasen-Disziplin

- Arbeite streng gemäss [ROADMAP.md](ROADMAP.md). Überspringe keine Phase und beginne keine Folgephase ohne explizite Freigabe.
- **Scope-Grenze für V1 der Analysis Engine:** Nur abgeschlossene Standard-Schachpartien (`rules == "chess"`) in `bullet`, `blitz` und `rapid`. Andere Modi (`daily`, `chess960`, sonstige Varianten) dürfen importiert und persistiert werden, müssen aber explizit als nicht-analysefähig markiert (`analysis_eligible = false`) und dürfen **niemals stillschweigend falsch analysiert** werden.

---

## 3. Lizenz-, Clean-Room- & Markenregeln

### 3.1 Projektlizenz & Fremdcode
- ChessLab ist aktuell ein **privates, selbst gehostetes Projekt** ohne öffentlichen Release. Eine spätere **GPL-3.0-kompatible** Veröffentlichung bleibt offen (bedingt durch `python-chess` = `GPL-3.0-or-later`).
- **Strikte Herkunftspflicht:** Jeder übernommene oder adaptierte Fremdcode muss vor Übernahme lizenzgeprüft und mit Quelle, Lizenz und Commit-SHA in [research/REFERENCES.md](research/REFERENCES.md) bzw. einem `THIRD_PARTY_NOTICES.md` dokumentiert werden.
- **Absolutes Kopierverbot (No-Copy-Liste):**
  - **Keine Lizenz (All Rights Reserved):** `TxClaudes/chess`, `Ginzoh/chess-review`, `cooperbuilds/chess-game-analyzer` → ausschliesslich konzeptionelle Analyse, **kein Code kopieren**.
  - **AGPL-3.0:** `lichess-org/lila`, `GuillaumeSD/Chesskit` → **kein Code kopieren** (nur Clean-Room-Nachimplementierung öffentlich dokumentierter Mathematik bzw. Nutzung der MIT-lizenzierten Pakete `scalachess`/`scalalib` mit Lizenzhinweis).
  - **Kommerzielle / Non-Commercial-Assets:** Keine geschützten Sound-Dateien (z. B. `T-Julsgaard` Audio-MP3s) oder CC-BY-NC/Freeware-Figurensets aus Dritt-Repos übernehmen.
- **Stockfish (`GPL-3.0-or-later`):** Ausschliesslich als externer UCI-Subprozess (`python-chess`), kein direktes C++-Linking.
- **Zulässige Datenquellen (Upstream):** `lichess-org/chess-openings` (`CC0-1.0`), Lichess-Puzzles (`CC0-1.0`).

### 3.2 Chess.com API & Brand Policy
- **Nur offizielle Public-API-Endpunkte** unter `https://api.chess.com/pub`. **Niemals** undokumentierte/private Endpunkte (wie `/callback/...`) aufrufen.
- **Sequenzielle Requests** mit beschreibendem `User-Agent`, `Accept-Encoding: gzip` und `If-None-Match` (`ETag`). Keine parallelen Requests gegen `api.chess.com`; Rate Limits niemals absichtlich provozieren.
- **Markenschutz:** Keine Chess.com-Farbpaletten, Figurensets, Sounds oder Move-Classification-Icons kopieren.

---

## 4. Technische Leitplanken

- **Python-Zielversion:** **Python 3.12** (lokal `/opt/homebrew/bin/python3.12`, 3.12.13). **Nicht** die lokal als `python3` verlinkte Alpha-Version `3.14.0a7` verwenden.
- **Architektur:** Modularer Monolith (FastAPI + SQLAlchemy + Alembic + SQLite WAL + DB-basierter Job Worker). Kein Kubernetes, kein Redis, keine Microservices ohne begründeten ADR in [docs/DECISIONS.md](docs/DECISIONS.md).
- **Strikte 3-Ebenen-Trennung:**
  1. **Rohdaten** (Chess.com-JSON, PGN) bleiben unverändert gespeichert.
  2. **Layer 1 (Engine Evaluation)** speichert unveränderte Stockfish-Rohdaten inkl. Binary-/NNUE-Hash, Suchprofil, WDL, Nodes, Tiefe und Abbruchgrund.
  3. **Layer 2 (Move Quality)** & **Layer 3 (Coaching Intelligence)** sind versionierte, wiederholbare Ableitungen über Layer 1.
- **Negative Evaluation-Loss-Werte:** Roh-Deltas (`raw_cp_delta`, `raw_win_pct_delta`, `raw_expected_score_delta`) unverändert speichern; niemals stillschweigend auf `0` kappen.
- **Stellungsrekonstruktion:** Reguläre Spielstellungen stets aus dem PGN und der vollständigen Zughistorie rekonstruieren — niemals blind dem historischen `fen`-Feld vertrauen (4-Feld- vs. 6-Feld-Drift).
- **Terminal- & Bound-Schutz:** Schachmatt, Patt, unzureichendes Material, Stellungswiederholung und 50-Zug-Regel vor Stockfish abfangen; UCI-`lowerbound`/`upperbound`-Zeilen verwerfen; vollständige Zughistorie (`position ... moves ...`) an Stockfish übergeben.

---

## 5. Git-, Datenschutz- & Test-Hygiene

- **Vor jedem Commit prüfen:**
  - Keine Secrets (`.env`, API-Keys, Passwörter) — mit `gitleaks` oder manueller Diff-Prüfung verifizieren.
  - Keine persönlichen Rohdaten, keine persönlichen PGNs, keine SQLite-Datenbanken (`data/*`, `*.db*`, `*.pgn`).
  - Keine Stockfish-Binaries, NNUE-Netze, Syzygy-Tabellen oder geklonten Referenz-Repositories.
- **Erlaubte Ausnahmen:** `.env.example` sowie kontrollierte, anonymisierte oder synthetische Testfixtures unter `tests/fixtures/` und `benchmarks/fixtures/`.
- **Commits & Push:** Nur lokal committen, wenn ausdrücklich beauftragt; niemals ohne expliziten Nutzerauftrag pushen.
- **Tests:** Jede Codeänderung ab Phase 1 braucht passende `pytest`-Tests; jede Coaching-Variante muss durch einen automatisierten Legalitäts-Check (`chess.Board`) abgesichert werden.
