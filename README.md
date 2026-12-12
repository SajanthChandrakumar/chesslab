# ChessLab

**Eigenständige, kostenlose und selbst gehostete Schachanalyse- und Trainingsplattform** mit dem konkreten Ziel, auf Chess.com (`sajanthinio`) in allen drei regulären Live-Spielmodi **1000 Elo** zu erreichen:

- **Bullet** (aktuell: `607` Elo, Bestwert: `757`, 332 gewertete / 355 totale Partien)
- **Blitz** (aktuell: `471` Elo, Bestwert: `858`, 537 gewertete / 547 totale Partien)
- **Rapid** (aktuell: `764` Elo, Bestwert: `811` laut `/stats`, 210 gewertete / 214 totale Partien)

*(Stand der Live-Abfrage via `research/scripts/verify_chesscom_api.py`: `2026-12-09T13:42:02Z`.)*

---

## Projektvision & Mehrwert

ChessLab reproduziert nicht bloss bestehende Chess.com-Statistiken, sondern liefert:

1. **Unbegrenzte, kostenlose Partieanalysen** ohne kostenpflichtige KI-APIs
2. **Nachvollziehbare, reproduzierbare Zugbewertungen** auf Basis von Stockfish (`UCI_ShowWDL`, Paired Root Evaluation, versionierte Engine- und Modellparameter)
3. **Belegbare Fehler- und Mustererkennung** (jede Coaching-Aussage muss durch Stellung oder legale Zugvarianten nachweisbar sein — keine halluzinierten Erklärungen)
4. **Automatisch generierte, persönliche Trainingsaufgaben** (Spaced Repetition aus eigenen Fehlern)
5. **Empirische Messung der tatsächlichen Trainingswirksamkeit** über Zeit und Spielmodi

Das langfristige Erfolgskriterium ist nicht die Anzahl implementierter Features, sondern **zuverlässige Analysequalität und messbare spielerische Verbesserung auf dem Weg zu 1000 Elo**.

---

## Projektstatus

- **Aktuelle Phase:** **Phase 5 – Game Review Interface (abgeschlossen & im Browser auf Desktop + Mobile abgenommen)**
- **Nächste Phase:** Phase 6 – Proxmox Deployment (startet erst nach expliziter Freigabe & Ziel-VM-Audit)
- **Umgebung:** Lokale Entwicklung auf macOS arm64 (Apple M5, 10 Kerne, 24 GB RAM, Python `3.12.13` in `.venv`, **Stockfish 19** `/opt/homebrew/bin/stockfish`, NNUE `nn-1a298aa575a0.nnue` eingebettet). Proxmox-Hardware-Audit bleibt vor produktiver Worker-Dimensionierung / Phase 6 offen.

### Ziel-Tech-Stack (Baseline)
- **Backend & Analyse:** Python 3.12, `python-chess`, Stockfish (externer UCI-Subprozess), `httpx`, FastAPI, SQLite (WAL), SQLAlchemy, Alembic
- **Frontend (ab Phase 5):** React, TypeScript
- **Betrieb & Qualitätssicherung:** Docker Compose, `pytest`, GitHub Actions
- **Architekturstil:** Modularer Monolith mit persistentem, datenbankbasiertem Job Worker (kein Kubernetes, kein Redis, keine unnötigen Microservices)

---

## Projektstruktur & Dokumentations-Landkarte

```text
chesslab/
├── README.md                  # Projektüberblick & Navigation (diese Datei)
├── AGENTS.md                  # Verbindliche Entwicklungs-, Lizenz- & Evidenzregeln
├── ROADMAP.md                 # Phasenplan (Phase 0–7) inkl. Abnahmekriterien
├── .env.example               # Versionierte Beispielkonfiguration (ohne Secrets)
├── .gitignore                 # Schutz vor Secrets, Rohdaten, DBs, Binaries & Fremd-Repos
├── docs/
│   ├── SPECIFICATION.md       # Funktionale & nicht-funktionale Anforderungen (Layer 1–3)
│   ├── ARCHITECTURE.md        # Modularer Monolith, Worker, Engine-Pool & Robustheit
│   ├── API_CONTRACT.md        # Verifizierter Chess.com-API-Vertrag (29 Archive / 1'123 Partien)
│   ├── DATA_MODEL.md          # SQLite-WAL-Zielschema (12 Kernentitäten + Cache)
│   ├── DECISIONS.md           # Architektur-Entscheidungsprotokoll (ADRs)
│   ├── OPEN_QUESTIONS.md      # Offene Forschungsfragen, Blocker & spätere Optimierungen
│   └── DEPLOYMENT.md          # Lokales Dev-Setup & Proxmox-Zielarchitektur
├── research/
│   ├── REFERENCES.md          # Quellcode- & Lizenzaudit aller 10 Referenzprojekte + 5 Dokus
│   ├── EVALUATION.md          # Mathematische Bewertungsmodelle A–E & Sonderfälle
│   ├── BENCHMARK.md           # Benchmark-, Validierungs- & Split-Verfahren
│   └── scripts/
│       └── verify_chesscom_api.py  # Reproduzierbares Phase-0-API-Auditskript (Python Stdlib)
├── backend/                   # Ab Phase 1: Python-Backend (FastAPI, Sync, Worker, Engine)
├── frontend/                  # Ab Phase 5: React/TypeScript Game-Review- & Trainings-UI
├── benchmarks/                # Ab Phase 4: Benchmark-Runner & kontrollierte Fixtures
├── tests/                     # Ab Phase 1: pytest-Testsuite & anonymisierte Fixtures
├── infra/                     # Ab Phase 6: Docker Compose, Backup- & Betriebs-Skripte
└── data/                      # Lokal ignoriert: SQLite-DBs, persönliche Rohdaten & Exporte
```

---

## Lokale CLI & Tests (Phase 1, Phase 2 & Phase 3)

```bash
# Phase 1: Datenbank & Chess.com Sync
.venv/bin/python -m chesslab.cli db-init
.venv/bin/python -m chesslab.cli fetch-profile --username sajanthinio
.venv/bin/python -m chesslab.cli import-full --username sajanthinio
.venv/bin/python -m chesslab.cli sync --username sajanthinio
.venv/bin/python -m chesslab.cli status
.venv/bin/python -m chesslab.cli quality-report

# Phase 2: Stockfish Analysis Core, Jobs & Benchmark
.venv/bin/python -m chesslab.cli engine-info --bench
.venv/bin/python -m chesslab.cli analyze-game --game-id 336 --profile quick
.venv/bin/python -m chesslab.cli enqueue-games --limit 3 --profile quick
.venv/bin/python -m chesslab.cli worker-start --workers 2 --once
.venv/bin/python -m chesslab.cli analysis-progress
.venv/bin/python -m chesslab.cli retry-failed
.venv/bin/python -m chesslab.cli show-analysis --game-id 336 --limit-plies 10
.venv/bin/python -m chesslab.cli benchmark --profiles quick,standard,deep --games-per-mode 1 --workers 2

# Phase 3: Classification & Accuracy (Layer 2 rein auf gespeicherten Layer-1-Daten)
.venv/bin/python -m chesslab.cli list-models
.venv/bin/python -m chesslab.cli classify-game --game-id 336 --model model_d_hybrid
.venv/bin/python -m chesslab.cli classify-games --models model_a_cpl,model_b_lichess,model_c_wdl,model_d_hybrid
.venv/bin/python -m chesslab.cli compare-models --game-id 953
.venv/bin/python -m chesslab.cli show-accuracy --game-id 953 --model model_d_hybrid
.venv/bin/python -m chesslab.cli explain-classification --game-id 953 --ply 19 --model model_d_hybrid
.venv/bin/python -m chesslab.cli list-uncertain --model model_d_hybrid

# Phase 4: Benchmark & Validation
.venv/bin/python -m chesslab.cli benchmark-dataset --seed 20261212
.venv/bin/python -m chesslab.cli benchmark-curated --model model_d_hybrid
.venv/bin/python -m chesslab.cli show-production-config

# Phase 5: Lokale Webanwendung (FastAPI + React/Vite + optionaler Worker)
./scripts/dev.sh            # UI: http://127.0.0.1:5173 · API: http://127.0.0.1:8000/api/v1/health
./scripts/dev.sh --worker   # inkl. lokalem Stockfish-Worker-Pool (2 Worker)
npm --prefix frontend test && npm --prefix frontend run build

# Automatisierte Tests (Standard: 100 % offline; Live-API & Stockfish explizit opt-in)
.venv/bin/pytest -v
.venv/bin/pytest -m stockfish -v
.venv/bin/pytest -m live_api -v
```

### Reproduzierbare Phase-0-API-Verifikation

Das eigenständige Phase-0-Auditskript prüft alle Monatsarchive von `sajanthinio` streng sequenziell (ohne Rohdaten im Repository abzulegen):

```bash
/opt/homebrew/bin/python3.12 research/scripts/verify_chesscom_api.py --pretty
```

---

## Lizenz- & Datenhygiene-Hinweise

- **Projektstatus:** Privates, selbst gehostetes Projekt ohne öffentlichen Release und ohne finale öffentliche Lizenz. Eine spätere **GPL-3.0-kompatible** Veröffentlichung wird bewusst offengehalten (insbesondere wegen `python-chess` unter `GPL-3.0-or-later` und Stockfish unter `GPL-3.0-or-later`).
- **Fremdcode-Disziplin:** Aus unlizenzierten Repositories (`TxClaudes/chess`, `Ginzoh/chess-review`, `cooperbuilds/chess-game-analyzer`) und AGPL-Repositories (`lichess-org/lila`, `GuillaumeSD/Chesskit`) wird **kein Quellcode übernommen** — es fliessen ausschliesslich dokumentierte Konzepte und eigenständige Clean-Room-Implementierungen ein. Siehe [research/REFERENCES.md](research/REFERENCES.md) und [docs/DECISIONS.md](docs/DECISIONS.md).
- **Markenschutz:** Gemäss Chess.com-API-Richtlinie werden keine Chess.com-Farbpaletten, Figurensets, Sounds oder Move-Classification-Glyphs kopiert.
- **Datenschutz:** Persönliche PGNs, SQLite-Datenbanken und `.env`-Dateien werden durch `.gitignore` strikt ausgeschlossen. Nur anonymisierte oder synthetische Testfixtures unter `tests/fixtures/` und `benchmarks/fixtures/` sowie `.env.example` dürfen kontrolliert versioniert werden.
