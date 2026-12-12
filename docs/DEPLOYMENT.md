# ChessLab – Entwicklungs- & Proxmox-Deployment-Konzept

Dieses Dokument beschreibt das lokale Entwicklungs-Setup (macOS) und das Zielbild für den späteren selbst gehosteten Betrieb auf dem bestehenden **Proxmox-Homeserver**. Es trifft bewusst **keine ungemessenen Performance-Annahmen**.

---

## 1. Lokale Entwicklungsumgebung (Bestätigter Ist-Stand `2026-12-09`)

- **Host:** macOS Darwin arm64 (`Apple M5`, 10 CPU-Kerne, 24 GB RAM)
- **Vorhandene Tools:**
  - `/opt/homebrew/bin/python3.12` (`3.12.13`) — **verbindliche Ziel-Runtime** (`.venv`)
  - **Stockfish 19** (`/opt/homebrew/bin/stockfish` → `/opt/homebrew/Cellar/stockfish/19/bin/stockfish`, SHA-256 `4f75fb47deaa8a29ddaaae206ab5edc6ebdfa9441e0e0fca3f15b95d9dae1c0f`, `apple-silicon 64bit NEON_DOTPROD POPCNT`, eingebettetes NNUE `nn-1a298aa575a0.nnue`, `GPL-3.0-or-later`; Installation reproduzierbar via `brew install stockfish`)
  - `node` (`26.4.0`), `npm`, `sqlite3` (`3.54.0`), `git`, `gh`, `gitleaks`, `brew`
- **Vor Phase 6 lokal optional nachzuinstallieren:**
  - Container-Runtime (`docker` / OrbStack / Colima) zum lokalen Testen der Docker-Compose-Builds.

---

## 2. Proxmox-Zielumgebung & vorläufige Zielkonfiguration

ChessLab läuft **völlig unabhängig** von anderen Projekten in einer eigenen Linux-VM mit Docker Compose. Auf demselben Proxmox-Host sollen langfristig neben **ChessLab** auch **Polar** und gegebenenfalls **Jarvis** betrieben werden — strikte Ressourcenlimits sind daher Pflicht.

### 2.0 Identifizierte Host-Hardware & vorläufige ChessLab-Zielkonfiguration *(Stand `2026-12-12`)*

**Bestätigte Proxmox-Host-Hardware:**
- **Modell:** HP ProDesk 400 G5 MT
- **CPU:** Intel Core i5-8500 (`6` physische Kerne / `6` Threads, `AVX2`-Unterstützung)
- **RAM:** `16 GB` DDR4 RAM *(Upgrade auf `32 GB` möglich)*
- **Storage:** `256 GB` SSD + `1 TB` zusätzliche HDD
- **Co-Tenancy (langfristig):** ChessLab, Polar und ggf. Jarvis

**Vorläufige ChessLab-VM-Zielkonfiguration *(noch keine verbindlich validierten Produktionsparameter!)*:**
- **Laufzeitumgebung:** Dedizierte Linux-VM mit Docker Compose
- **vCPUs / RAM / Disk:** `4` vCPUs, `4 GB` RAM, `40 GB` SSD-Speicher
- **Stockfish-Worker-Pool:** `3` parallele Stockfish-Prozesse (`Threads = 1`, `Hash = 64 MB` pro Prozess) — lässt mindestens `1` vCPU innerhalb der VM für OS/API/SQLite frei
- **Engine-Build:** Stockfish 19 mit passendem `x86-64-avx2`-Build *(vorausgesetzt, die Ziel-VM reicht `avx2` via Proxmox-CPU-Typ `host` tatsächlich durch)*
- **Storage-Trennung:** SQLite-WAL-Datenbank auf der `256 GB` SSD (innerhalb der `40 GB` VM-Disk); WAL-sichere Backups auf der zusätzlichen `1 TB` HDD
- **Ressourcenkontrolle:** Konfigurierbare CPU- und RAM-Limits auf VM- und Container-Ebene

> [!IMPORTANT]
> Die Hardware ist damit grundsätzlich identifiziert. **Unbestätigt und vor dem produktiven Deployment (Phase 6) zwingend zu prüfen** bleiben:
> 1. Tatsächliche Proxmox-Host-Auslastung (inkl. Parallelbetrieb von Polar / ggf. Jarvis)
> 2. Verfügbare CPU-Flags innerhalb der Ziel-VM (`avx2`, `bmi2`, `popcnt`)
> 3. Empirische Stockfish-19-Performance (`stockfish bench` und `chesslab benchmark`) innerhalb der Ziel-VM

### 2.1 Verbindliche Ziel-VM-Verifikations-Checkliste (vor produktiver Worker-Dimensionierung / Phase 6)
```bash
# Auf dem Proxmox-Host / Ziel-Guest ausführen:
lscpu | grep -E "Model name|CPU\(s\)|Flags"
grep -oE "avx512|avx2|bmi2|sse4_1|popcnt|asimd|dotprod" /proc/cpuinfo | sort -u
free -h
df -h
# Nach Installation der offiziellen stabilen Stockfish-19-Linux-Binary:
stockfish bench 16 1 13
# Reproduzierbarer Ziel-VM-Benchmark (Phase-4-Protokoll vor Produktivbetrieb):
.venv/bin/python -m chesslab.cli engine-info --bench
.venv/bin/python -m chesslab.cli benchmark --profiles quick,standard --games-per-mode 1 --workers 3
# Verifiziert auf HP ProDesk 400 G5 MT (4 vCPUs, 4 GB RAM, 3 Worker, 64 MB Hash):
# - Effektive NPS je Worker und 3-Worker-Skalierung (ohne CPU-Throttling von Polar/Proxmox)
# - Peak-RAM unter 4 GB Limit (Ziel: <= 1.2 GB für 3x SF19 + Python + OS-Reserve)
# - SQLite-WAL-I/O auf der 256-GB-SSD & Backup-Durchsatz auf der 1-TB-HDD
```

### 2.2 Technische Anforderungen & Plattformunterschiede (macOS arm64 vs. Linux x86-64)
- **CPU-Architektur & ISA:** Auf dem Entwicklungs-Mac nutzt Stockfish 19 `apple-silicon` (`NEON_DOTPROD POPCNT`). Auf einem typischen x86-64-Proxmox-Server muss das zur CPU passende offizielle Stockfish-19-Release-Binary gewählt werden (`x86-64-avx512`, `x86-64-bmi2`, `x86-64-avx2` oder `x86-64-sse41-popcnt`; in Proxmox VM CPU-Typ `host` statt `kvm64` aktivieren, sonst fehlen AVX2/BMI2!).
- **Worker-Konfiguration:** Konservative Startregel `STOCKFISH_WORKERS = max(1, min(4, vCPUs - 1))`, jeder Worker mit `Threads = 1` und `nice -n 10`.
- **Geschätzter RAM-Bedarf (abgeleitet aus Apple-M5-Messung):**
  - Python-Prozess Peak RSS: `~70–100 MB`
  - Je Stockfish-19-Subprozess (eingebettetes `~100 MB` NNUE + `64 MB` Hash + Such-Overhead): `~200–250 MB`
  - Richtwert: `2` Worker ≈ `~0.7–1.0 GB` RAM, `4` Worker ≈ `~1.3–1.8 GB` RAM (empfohlene VM-Mindestausstattung: `4 GB` RAM inkl. OS/SQLite-Page-Cache).
- **SQLite- & Storage-Anforderungen:**
  - Aktuelle Phase-1-DB (`1'123` Partien, `70'365` Halbzüge): wenige zehn MB.
  - Vollständige Phase-2-`evaluations` (`~140'000–200'000` Zeilen inkl. Paired Root & Adaptive) + `position_cache`: geschätzt `~150–400 MB` inkl. Indizes und WAL-Spielraum; SSD/NVMe-Storage dringend empfohlen (kein NFS für SQLite-WAL!).
- **Plattformunterschiede & Cache-Verhalten:**
  - Durch `platform_arch` und `binary_sha256` im `engine_fingerprints`- und `position_cache`-Key werden macOS-arm64- und Linux-x86-64-Ergebnisse sauber getrennt — keine stille Vermischung zwischen Plattformen!
  - Die exakten NPS-Werte, optimale Worker-Zahl und Gesamtlaufzeit müssen vor Phase 6 per `.venv/bin/python -m chesslab.cli benchmark` **innerhalb der Ziel-VM** neu vermessen werden.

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
