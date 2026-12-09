# ChessLab – Entwicklungs- & Proxmox-Deployment-Konzept

Dieses Dokument beschreibt das lokale Entwicklungs-Setup (macOS) und das Zielbild für den späteren selbst gehosteten Betrieb auf dem bestehenden **Proxmox-Homeserver**. Es trifft bewusst **keine ungemessenen Performance-Annahmen**.

---

## 1. Lokale Entwicklungsumgebung (Bestätigter Ist-Stand `2026-12-09`)

- **Host:** macOS Darwin arm64 (`Apple M5`, 10 CPU-Kerne, 24 GB RAM)
- **Vorhandene Tools:**
  - `/opt/homebrew/bin/python3.12` (`3.12.13`) — **verbindliche Ziel-Runtime**
  - `python3.13`, `python3.14.0a7` *(Warnung: Standard-`python3` im `PATH` ist Alpha `3.14.0a7` → im Projekt stets explizit `python3.12` / `.venv` nutzen!)*
  - `node` (`26.4.0`), `npm`, `sqlite3` (`3.54.0`), `git`, `gh`, `gitleaks`, `brew`
- **Vor Phase 2 lokal nachzuinstallieren:**
  - `stockfish` (z. B. `brew install stockfish` — inkl. Prüfung von Version und NNUE-Hash)
  - Python-3.12-Virtualenv (`.venv`) mit `pytest`, `ruff`, `fastapi`, `sqlalchemy`, `alembic`, `httpx`, `python-chess`
- **Vor Phase 6 lokal optional nachzuinstallieren:**
  - Container-Runtime (`docker` / OrbStack / Colima) zum lokalen Testen der Docker-Compose-Builds.

---

## 2. Proxmox-Zielumgebung (Pre-Phase-2 Hardware-Audit ausstehend)

ChessLab läuft **völlig unabhängig** von anderen Projekten in einer eigenen Proxmox-VM (empfohlen für saubere Docker-Isolation) oder einem dedizierten LXC-Container.

### 2.1 Verbindliche Hardware-Audit-Checkliste (vor Phase 2 durchzuführen)
Vor der Festlegung von Worker-Anzahl, Hash-Grösse und Suchbudgets müssen auf der Ziel-VM/LXC folgende Fakten gemessen werden:

```bash
# Auf dem Proxmox-Host / Ziel-Guest ausführen:
lscpu | grep -E "Model name|CPU\(s\)|Flags"
grep -oE "avx512|avx2|bmi2|sse4_1|popcnt|asimd|dotprod" /proc/cpuinfo | sort -u
free -h
df -h
# Nach Stockfish-Installation:
stockfish bench 16 1 13
```

Zu dokumentierende Werte (später hier eintragen):
- CPU-Modell & unterstützte Stockfish-ISA (`x86-64-avx2`, `x86-64-bmi2`, `x86-64-sse41-popcnt` etc.)
- Zugewiesene vCPUs & RAM
- Speicherart (SSD/NVMe vs. HDD) & freier Plattenplatz (für SQLite + Backups + optionale Syzygy-3-4-5-Tabellen ~1 GB)
- Gemessene Nodes/Sekunde (`nps`) pro Single-Thread-Stockfish-Prozess

---

## 3. Zielarchitektur für Docker Compose (ab Phase 6, `infra/`)

Schlanke, wartbare Container-Aufteilung (kein Kubernetes, kein Redis):

| Service | Aufgabe | Ressourcen-Prinzip |
|---|---|---|
| `chesslab-api` | FastAPI + statisches React-Frontend-Bundle (oder separater Reverse-Proxy) | Geringe CPU/RAM-Limits; keine direkten Stockfish-Suchen |
| `chesslab-worker` | Persistenter DB-Job-Worker + Stockfish-Prozesspool (`N x Threads=1`) + periodischer Chess.com-Sync | Harte CPU-/RAM-Limits, `nice`-Priorität, gemeinsames SQLite-Volume mit `api` |
| `chesslab-backup` *(oder Host-Cron/Systemd-Timer)* | Automatisierte WAL-sichere SQLite-Backups | Kurzlaufend, schreibt auf getrenntes Backup-Ziel |

### 3.1 Proxmox- & Container-Ressourcenlimits (Pflicht vor Produktivbetrieb)
- **CPU-Begrenzung:** `chesslab-worker` erhält explizite `cpus`-Quote (z. B. maximal `vCPUs - 1`), damit der Proxmox-Host, andere Dienste und die ChessLab-UI jederzeit reaktionsfähig bleiben.
- **CPU-Priorität:** Stockfish-Subprozesse werden mit niedriger Scheduling-Priorität (`nice -n 10`) gestartet.
- **RAM-Begrenzung:** Explizites `mem_limit` je Container, dimensioniert nach `STOCKFISH_WORKERS * (STOCKFISH_HASH_MB + NNUE-/Prozess-Overhead ~150 MB) + Python-Reserve`.
- **Disk-Schutz:** Begrenzte Log-Rotation (`json-file`, `max-size: 10m`, `max-file: 3`), regelmässiges WAL-Checkpointing und kontrollierte `position_cache`-Bereinigung.
- **Non-Root-Ausführung:** Container laufen unter einem unprivilegierten Nutzer (`UID/GID` passend zum persistenten Volume).

---

## 4. Backup- & Restore-Verfahren (SQLite WAL)

> [!WARNING]
> **Niemals rohes `cp chesslab.db` auf eine laufende WAL-Datenbank anwenden!** Ohne konsistenten Snapshot der `-wal`- und `-shm`-Dateien droht Datenbankkorruption.

### 4.1 Sicheres Online-Backup
Zulässige Verfahren im laufenden Betrieb:
1. **Primär (`VACUUM INTO` — kompakt, defragmentiert, WAL-sicher):**
   ```bash
   sqlite3 /data/chesslab.db "VACUUM INTO '/backups/chesslab-$(date -u +%Y%m%dT%H%M%SZ).db';"
   ```
2. **Alternative (SQLite Online Backup API `.backup`):**
   ```bash
   sqlite3 /data/chesslab.db ".backup '/backups/chesslab-$(date -u +%Y%m%dT%H%M%SZ).db'"
   ```
3. **Integritätsprüfung nach jedem Backup:**
   ```bash
   sqlite3 /backups/latest.db "PRAGMA integrity_check;"
   ```
   Nur bei Rückgabe `ok` gilt das Backup als gültig; anschliessend komprimieren (`zstd`/`gzip`) und nach Aufbewahrungsplan rotieren (z. B. 7 tägliche + 4 wöchentliche + 6 monatliche Snapshots, idealerweise zusätzlich auf Proxmox Backup Server / externes Ziel).

### 4.2 Restore-Verfahren & Pflicht-Drill
1. `chesslab-worker` und `chesslab-api` stoppen (`docker compose stop`).
2. Vorhandene `chesslab.db`, `chesslab.db-wal` und `chesslab.db-shm` in ein Quarantäne-Verzeichnis verschieben (alle 3 Dateien!).
3. Verifiziertes Backup als `chesslab.db` wiederherstellen und `PRAGMA integrity_check;` prüfen.
4. Container starten; Worker führt automatisch Job-Recovery für ggf. unterbrochene Jobs aus.
5. **Abnahmekriterium Phase 6:** Mindestens ein vollständig dokumentierter Backup-&-Restore-Drill auf einer Testkopie ohne Datenverlust.

---

## 5. Monitoring, Logging & sicherer Zugriff

- **Healthchecks:** `GET /api/health` prüft DB-Lesbarkeit, WAL-Modus, letztes Worker-Heartbeat-Alter und Stockfish-Erreichbarkeit.
- **Strukturiertes Logging:** JSON-Logs mit `job_id`, `game_id`, `analysis_run_id`, `stop_reason`, Laufzeit und Fehlerursache (ohne persönliche Roh-PGNs im Log-Spam).
- **Sicherer Zugriff (Privates Self-Hosting):**
  - Standardmässig **keine direkte öffentliche Internet-Exposition** ohne Schutz.
  - Empfohlene Optionen für Phase 6: reiner LAN-Zugriff, Zugriff über persönliches VPN (WireGuard / Tailscale) oder Reverse-Proxy mit TLS + Authentifizierung.
  - Secrets liegen ausschliesslich in nicht-versionierter `.env` mit `chmod 600` auf dem Server.
