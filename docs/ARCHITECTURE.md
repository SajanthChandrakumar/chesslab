# ChessLab – Systemarchitektur

ChessLab folgt der Baseline-Architektur eines **modularen Monolithen mit persistentem, datenbankbasiertem Job Worker** auf Basis von FastAPI, SQLAlchemy/Alembic, SQLite (WAL) und einem Single-Thread-Stockfish-Prozesspool. Es gibt bewusst **kein Kubernetes, kein Redis und keine Microservices**.

---

## 1. Gesamtüberblick (Komponentenarchitektur)

```mermaid
flowchart TB
    subgraph Client["Frontend (ab Phase 5)"]
        UI["React + TypeScript SPA"]
    end

    subgraph Monolith["ChessLab Modularer Monolith (Python 3.12)"]
        API["FastAPI HTTP Layer\n(REST API, Read Queries, Job Enqueue)"]
        Sync["Chess.com Sync Module\n(Sequential HTTPX, ETag/304, PGN Parser)"]
        Worker["Persistent DB Job Worker\n(Polling, Lease/Heartbeat, Retry, Recovery)"]
        EnginePool["Stockfish Process Pool\n(N x Threads=1 Subprocesses, UCI_ShowWDL)"]
        Layer2["Layer 2: Classification & Accuracy\n(Versioned Models A-E, Re-classifiable)"]
        Layer3["Layer 3: Coaching & Tactics\n(Board-verified SEE/Motifs, Training Gen)"]
    end

    subgraph Storage["Persistenz (lokal / Proxmox Volume)"]
        DB[("SQLite (WAL Mode)\nRaw + Layer 1 + Layer 2 + Layer 3 + Jobs + Cache")]
        Backup["Online WAL Backup\n(VACUUM INTO / .backup)"]
    end

    External["Chess.com Published-Data API\n(api.chess.com/pub)"]

    UI <-->|"HTTP / JSON"| API
    API <--> DB
    Sync -->|"Sequential GET + If-None-Match"| External
    Sync --> DB
    Worker <-->|"Atomic Claim (BEGIN IMMEDIATE)"| DB
    Worker --> Sync
    Worker --> EnginePool
    Worker --> Layer2
    Worker --> Layer3
    EnginePool -->|"UCI stdin/stdout"| SF["Stockfish Binary (GPLv3)"]
    DB -.->|"Scheduled Snapshot"| Backup
```

---

## 2. Modulstruktur im Backend (`backend/`)

Geplante logische Modulgrenzen innerhalb eines einzelnen Python-Pakets (`backend/chesslab/`):

| Modul | Verantwortung | Abhängigkeiten |
|---|---|---|
| `config/` | Typisierte Einstellungen (`.env`), Validierung, Runtime-/Engine-Konstanten | Stdlib / Pydantic |
| `db/` | SQLAlchemy-Engine (SQLite WAL Pragmas), Session-Factory, Alembic-Migrationen, Repositories | SQLAlchemy, Alembic |
| `ingestion/` | Sequenzieller Chess.com-API-Client (`httpx`), `ETag`/`304`-Sync, PGN-Parser, Stellungsrekonstruktion, Fallback-Identitäten | `httpx`, `python-chess`, `db` |
| `engine/` | Stockfish-UCI-Wrapper, Engine-Fingerprinting (SHA-256), Single-Thread-Prozesspool, Cold-TT Paired Root Evaluation, Cache-Lookup | `python-chess`, `db` |
| `evaluation/` | Layer-2-Bewertungsmodelle (A–E), Rohdelta-Berechnung, Sonderfallregeln, Accuracy-Aggregation, CC0-Eröffnungsbuch | `python-chess`, `db` |
| `coaching/` | Layer-3-Taktikdetektoren (SEE, Gabel, Fesselung, Spiess, Matt, Drohung), Legalitäts-Verifier, Fehlermuster, Trainingsaufgaben | `python-chess`, `db` |
| `jobs/` | DB-Job-Queue, Lease/Heartbeat, Crash-Recovery, Retry-Backoff, Scheduler-Loop | `db`, `ingestion`, `engine`, `evaluation`, `coaching` |
| `api/` | FastAPI-Router, Pydantic-Schemas, Healthchecks (nur dünne Orchestrierung, keine Engine-Calls im Request-Thread!) | FastAPI, `db`, `jobs` |

**Strikte Regel:** Der FastAPI-HTTP-Prozess startet **niemals** synchrone Stockfish-Vollanalysen im Request-Pfad. Alle zeitintensiven Operationen (Sync, Partieanalyse, Re-Klassifizierung, Benchmark-Batch) laufen über persistente Einträge in `jobs`.

---

## 3. Datenfluss der 3-Ebenen-Analysepipeline

```mermaid
flowchart LR
    Raw["1. Rohdaten\n(games.raw_json, games.raw_pgn)"] --> Parse["2. PGN-Rekonstruktion\n(moves: ply, san, uci, fen_before/after, clk)"]
    Parse --> Gate{"analysis_eligible?\n(chess + bullet/blitz/rapid)"}
    Gate -- "Nein" --> Skip["Importiert, nicht analysiert\n(ineligible_reason)"]
    Gate -- "Ja" --> L1["3. Layer 1: Stockfish Pool\n(Paired Root + WDL + Cold-TT + Cache)"]
    L1 --> EvalDB[("evaluations + analysis_runs")]
    EvalDB --> L2["4. Layer 2: Move Quality\n(Raw Deltas + Classification + Accuracy)"]
    L2 --> ClassDB[("classifications")]
    ClassDB --> L3["5. Layer 3: Coaching\n(Board-verified Tactics + Puzzles)"]
    L3 --> CoachDB[("tactical_errors + training_puzzles")]
```

**Wiederverwendbarkeit von Layer 1:** Wenn ein neues Klassifizierungsmodell (`model_version`) entwickelt wird, liest Layer 2 die gespeicherten `evaluations` + `moves` und schreibt neue, versionierte Datensätze in `classifications`, **ohne** Stockfish erneut auszuführen.

---

## 4. Stockfish-Prozesspool & Reproduzierbarkeit

### 4.1 Warum N× Single-Thread-Prozesse statt `Threads > 1`?
Das Quellcode-Audit von `official-stockfish/Stockfish` (`feb944e2`, [research/REFERENCES.md](../research/REFERENCES.md)) hat 4 Ursachen für Lazy-SMP-Nichtdeterminismus bei `Threads > 1` belegt (lockless racy Transposition Table, geteilte NUMA-Histories, Thread-ID-Diversifikation, asynchrone Stop-Polls). Gleichzeitig belegt `Ginzoh/chess-review`, dass Multi-Thread-Overhead bei festem Budget sogar langsamer sein kann.

**Architekturbeschluss (Baseline, empirisch zu prüfen):**
- Jeder Worker-Slot betreibt einen eigenen nativen Stockfish-OS-Subprozess mit **`Threads = 1`**.
- Parallelisierung erfolgt über `N` unabhängige Single-Thread-Prozesse (`STOCKFISH_WORKERS`, konservativ begrenzt auf `<= verfügbarer Kerne - 1`).
- Jeder Subprozess wird beim Start mit `UCI_ShowWDL = true` und konfiguriertem `Hash` (`STOCKFISH_HASH_MB`, Baseline `64` MiB) initialisiert und per SHA-256 (Binary + NNUE) gefingerprinted.

### 4.2 Cold-TT- & Paired-Root-Ausführung
1. **Terminal-Check vor Engine:** `board.is_checkmate()`, `is_stalemate()`, `is_insufficient_material()`, `is_seventyfive_moves()`, `is_fivefold_repetition()`, `can_claim_fifty_moves()`/`can_claim_threefold_repetition()` werden vor UCI-Aufrufen geprüft.
2. **Cache-Check:** Vor jedem Engine-Aufruf wird `position_cache` mit vollständigem zusammengesetztem Schlüssel geprüft (inkl. Stellungshistorie/Wiederholungen, Engine-/NNUE-Hash, Suchprofil, MultiPV, Cold-TT-Flag).
3. **Cold-TT-Reset:** Bei `cold_tt = true` (Standard für Paired Root Evaluations und Validation-Läufe) wird vor der Root-Suche und vor der gepaarten `searchmoves`-Suche `ucinewgame` (inkl. `isready`-Barriere; `Clear Hash`-Bedarf wird in Phase 2 getestet) gesendet.
4. **Vollständige Zugliste:** Übergabe an `python-chess` über ein `chess.Board` mit intaktem `move_stack` ab Startstellung, sodass `position startpos moves ...` an Stockfish gesendet wird.
5. **Suchlimit:** `Limit(nodes=node_budget, time=movetime_cap_s)`. Danach Prüfung, ob `nodes_searched >= node_budget` (`stop_reason = "nodes_limit"`) oder das Zeitlimit gegriffen hat (`stop_reason = "movetime_cap"`).
6. **Bound-Filterung:** `info`-Einträge mit `lowerbound`/`upperbound` werden verworfen.

---

## 5. Robustheit, Persistenz & Fehlerbehandlung

### 5.1 Engine-Absturzbehandlung
- **Ursachen:** Stockfish 19 terminiert bei ungültigem FEN/Zug hart mit `std::exit(1)`; daneben sind OOM-Kills oder UCI-Hänger möglich.
- **Schutzmassnahmen:**
  1. **Präventive Validierung:** Vor jedem UCI-Aufruf wird `board.is_valid()` geprüft; illegale Züge/FENs werden nie an Stockfish übergeben.
  2. **Watchdog & Timeout:** Jeder UCI-Befehl läuft mit hartem Timeout (`movetime_cap_ms + 5000 ms`).
  3. **Prozess-Respawn & Isolation:** Bei `EngineTerminatedError` oder Timeout wird der betroffene Subprozess sauber gekillt (`terminate()` → `kill()`), Exit-Code/Stderr protokolliert und ein frischer Prozess gestartet.
  4. **Circuit Breaker:** Tritt derselbe Fehler bei einer spezifischen Stellung wiederholt auf (`max_position_retries = 2`), wird die Evaluation mit `stop_reason = "error"` protokolliert und der Job gemäss Retry-Strategie behandelt, statt den Worker in eine Endlosschleife zu stürzen.

### 5.2 Worker-Neustart & Job Recovery
- **Lease-/Heartbeat-Modell:**
  - Beim Claimen eines Jobs setzt der Worker `status = 'running'`, `worker_id`, `locked_at`, `lease_expires_at = now + lease_ttl_s` (z. B. `120 s`).
  - Während langer Analysen verlängert der Worker `lease_expires_at` periodisch nach jedem abgeschlossenen Halbzug (Heartbeat).
- **Crash-Recovery beim Start & periodisch:**
  - Findet ein Worker beim Start (oder im Sweeper-Takt) Jobs mit `status = 'running'` und `lease_expires_at < now`, werden diese atomar zurückgesetzt:
    - Wenn `attempt_count < max_attempts`: zurück auf `status = 'queued'` mit exponentiellem Backoff (`run_after`).
    - Wenn `attempt_count >= max_attempts`: Übergang in `status = 'failed'` mit letzter Fehlermeldung (Dead-Letter).
  - Teilweise bereits berechnete `evaluations` eines abgebrochenen `analysis_run` bleiben über `position_cache` (oder resumable ply-Checkpoints) nutzbar bzw. ein abgebrochener `analysis_run` wird sauber als `status = 'failed'` / `'superseded'` markiert, bevor ein sauberer Retry-Run erstellt wird.

### 5.3 Idempotente Analyseaufträge & Retry-Strategie
- **Idempotenz-Schlüssel (`jobs.idempotency_key`):** Eindeutiger deterministischer Schlüssel je fachlichem Auftrag, z. B.:
  - Sync: `sync:chesscom:{username}:{YYYY-MM}` (für aktuelle Monate zeitfenstergesteuert)
  - Engine-Analyse: `analyze:{game_id}:{search_profile}:{engine_config_digest}`
  - Klassifizierung: `classify:{analysis_run_id}:{model_version}`
- Ein `UNIQUE`-Constraint (für aktive Jobs `queued`/`running`, oder per `ON CONFLICT DO NOTHING`) verhindert doppelte Jobs bei Mehrfachklicks, Cron-Überlappungen oder Restarts.
- **Retry-Backoff:** Exponentiell mit Jitter (`30 s`, `120 s`, `600 s`, `max_attempts = 3` für Engine-Jobs; `60 s`, `300 s`, `1800 s` für transient fehlgeschlagene HTTP-Sync-Jobs; HTTP `404`/`410` oder PGN-Syntaxfehler sind **nicht** retrybar und gehen sofort in permanenten Fehler-/Skip-Zustand).

### 5.4 SQLite-WAL-Transaktionen & Schreibkonkurrenz
SQLite im WAL-Modus erlaubt beliebige parallele Leser bei genau einem gleichzeitigen Schreiber. Da API-Prozess und Worker-Prozess auf dieselbe Datei zugreifen können, gelten verbindliche DB-Regeln:

- **Pflicht-PRAGMAs auf jeder Connection:**
  - `PRAGMA journal_mode = WAL;`
  - `PRAGMA synchronous = NORMAL;` (guter Haltbarkeits-/Performance-Kompromiss im WAL-Modus; für Backups `FULL` optional)
  - `PRAGMA foreign_keys = ON;`
  - `PRAGMA busy_timeout = 5000;` (5 Sekunden Wartezeit bei Schreibkonflikten statt sofortigem `SQLITE_BUSY`)
  - `PRAGMA temp_store = MEMORY;`
- **Schreibtransaktionen:**
  - Explizites **`BEGIN IMMEDIATE`** für schreibende Transaktionen (verhindert Deadlocks durch nachträgliches Upgrade von `DEFERRED`-Lese- auf Schreibtransaktionen!).
  - **Kurze Transaktionen:** Niemals eine SQLite-Transaktion während eines Stockfish-Aufrufs oder HTTP-Requests offen halten! Muster: DB lesen & Commit → externe Arbeit (HTTP / Stockfish) → kurzes `BEGIN IMMEDIATE` + Batch-Write + Commit.
  - **WAL-Checkpointing:** Standard-`wal_autocheckpoint = 1000` Seiten plus periodisches `PRAGMA wal_checkpoint(TRUNCATE)` in ruhigen Phasen, um unkontrolliertes Wachstum der `-wal`-Datei zu verhindern.

### 5.5 Cache-Invalidierung (`position_cache`)
- Ein Cache-Eintrag wird **niemals in-place mutiert**, sondern über einen deterministischen zusammengesetzten Schlüssel adressiert:
  `cache_key = sha256(position_history_hash | halfmove_clock | engine_binary_sha256 | nnue_sha256 | search_profile | node_budget | movetime_cap_ms | multipv | cold_tt | syzygy_signature | restricted_move_uci)`
- **Konsequenzen:**
  - Ein Stockfish-Update (neuer `engine_binary_sha256` oder `nnue_sha256`) invalidiert alte Einträge automatisch durch neuen Schlüssel — historische Analysen bleiben nachvollziehbar, neue Läufe vermischen niemals Ergebnisse unterschiedlicher Engine-Versionen.
  - Time-capped (`is_time_capped = true`) oder fehlerhafte (`stop_reason = 'error'`) Ergebnisse werden **nicht** als gültige wiederverwendbare Cache-Treffer in `position_cache` aufgenommen (oder explizit markiert und nicht als vollwertiger Treffer bedient).
  - Stellungswiederholungen und 50-Zug-Zähler sind über `position_history_hash` (Hash der 4-Feld-EPD + relevante Wiederholungszähler seit letztem Bauernzug/Schlagzug) + `halfmove_clock` exakt abgebildet.
  - Aufräumen veralteter Engine-Versionen erfolgt über explizite Maintenance-Jobs (`DELETE FROM position_cache WHERE engine_binary_sha256 != :current`).

### 5.6 Backup, Restore & Proxmox-Ressourcenlimits
Siehe vollständige Betriebs- und Recovery-Spezifikation in [docs/DEPLOYMENT.md](DEPLOYMENT.md) (online WAL-sichere Snapshots via `sqlite3 ... "VACUUM INTO '...'"` bzw. SQLite Online Backup API, verifizierter Restore-Drill, Docker-Compose-CPU/RAM-Limits).
