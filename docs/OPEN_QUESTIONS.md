# ChessLab – Offene Punkte, Blocker & Forschungsfragen

Dieses Dokument trennt strikt zwischen **echten Blockern** (nach Zielphase), **offenen technischen Forschungsfragen**, **späteren Optimierungen** und **persönlichen Forschungsfragen** der späteren Personal Improvement Engine (Phase 7).

---

## 1. Echte Blocker (nach Phase)

### 1.1 Blocker für Phase 1 (Data Acquisition)
- **Keine echten technischen Blocker vorhanden.**
  - Alle 5 offiziellen Chess.com-Endpunkte, alle 29 Archive von `sajanthinio` (1'123 Partien), HTTP-Header (`ETag`/`304`/`gzip`) und das Datenmodell sind verifiziert.
  - Offene Bewertungsmodelle und Proxmox-Hardwaredaten blockieren Phase 1 ausdrücklich **nicht**.
- *Voraussetzung zum Start von Phase 1:* Anlage einer lokalen Python-3.12-Virtualenv (`.venv`) mit `httpx`, `sqlalchemy`, `alembic`, `python-chess`, `fastapi`, `pytest`.

### 1.2 Blocker für Phase 2 (Stockfish Analysis Core)
- **B-2.1 Lokale Stockfish-Installation (macOS arm64):** `stockfish` ist aktuell lokal noch nicht installiert (`which stockfish` → nicht gefunden). Benötigt für Phase-2-Integrationstests und lokale Suchbudget-Messungen.
- **B-2.2 Proxmox-Hardware-Audit:** Die tatsächlichen Hardware-Ressourcen der geplanten Proxmox-VM/LXC (CPU-Modell, physische/logische Kerne, x86-64 ISA `avx2`/`bmi2`/`sse41` vs. ARM, verfügbarer RAM, SSD/NVMe-I/O) sind noch nicht vermessen. Erforderlich vor finaler Festlegung der Worker-Zahl, Hash-Grösse und realistischer Durchsatz-Erwartungen.

### 1.3 Blocker für Phase 4 (Benchmark & Validation)
- **B-4.1 Begrenzte Chess.com-`accuracies`-Verfügbarkeit in Bullet:** Über alle 29 Archive besitzen nur **19 von 355 Bullet-Partien** (`5.35 %`) Chess.com-`accuracies` (Rapid: `51/214`, Blitz: `107/547`). Für den Chess.com-Accuracy-MAE-Vergleich ist daher ein eigenes Accuracy-Referenz-Subset nötig (oder gezieltes Auslösen von Chess.com Game Reviews für weitere Bullet-Partien), während das eigentliche schachliche Korrektheits-Benchmark unabhängig auf dem Validation-Oracle basiert.

### 1.4 Blocker für Phase 6 (Proxmox Deployment)
- **B-6.1 Lokale Docker-Installation / Proxmox-Container-Host:** `docker` ist lokal noch nicht installiert; Ziel-Netzwerk-/Zugriffsmodell auf Proxmox (reines LAN, WireGuard/Tailscale-VPN oder Reverse-Proxy mit TLS/Auth) muss vor Phase 6 festgelegt werden.

---

## 2. Offene technische Forschungsfragen (Phase 2–4)

- **F-1 Optimaler Node-Budget-Kompromiss (`Quick`/`Standard`/`Deep`/`Validation`):** Liefern `100k` / `500k` / `2M` / `10M+` Nodes auf realen 400–1200-Elo-Partien von `sajanthinio` den besten Trade-off zwischen Laufzeit, Blunder-Recall und Bewertungsstabilität?
- **F-2 `ucinewgame` allein vs. `ucinewgame` + `Clear Hash`:** Reicht `ucinewgame` + `isready` bei Stockfish 18/19 (`Threads = 1`) für 100 % bit-identische Reproduzierbarkeit bei Paired Root Evaluations (wie `T-Julsgaard` für SF18 mass: `0.0000000000` Differenz bei ~28 % Zeitersparnis), oder erfordert SF19 zusätzliches `Clear Hash`?
- **F-3 Stockfish native WDL vs. Lichess-Logistik als Expected-Score-Basis:** Schneidet Stockfish-natives `(W + D/2) / 1000` aus `UCI_ShowWDL` (versionsstabil über SF-Upgrades) oder die Lichess-Kurve (`0.00368208`) auf dem Hold-out-Testset bei 400–1200 Elo besser ab?
- **F-4 Pass-2 Mate Hunt notwendig unter `go nodes`?** Wie hoch ist die Matt-Erkennungsrate bei `500k` Nodes ohne Pass-2 Mate Hunt im Vergleich zu `Ginzoh`s Befund (43–51 % bei flacher Tiefe d12/d16)?
- **F-5 `uncertain`-Kalibrierung:** Welche konkreten Schwellen (Score-Drift zwischen Quick und Deep, `is_time_capped`, extreme negative Loss-Werte) trennen echte Suchinstabilität zuverlässig von normalem Rauschen?
- **F-6 Unbestätigte Chess.com-HTTP-Randfälle:** Exaktes Format von `HTTP 429` (`Retry-After`), `HTTP 301`/`404`/`410` und `User-Agent`-Ablehnungen (bewusst nicht provoziert in Phase 0).
- **F-7 Warum weicht `/stats.chess_rapid.best` (`811`) vom höchsten Rapid-Partierating (`817` am `2025-03-25`) ab?** Hypothese: unrated/provisional/RD-Filter oder Spielabbruch-Regel auf Chess.com — in Phase 1 am importierten Datensatz überprüfbar.

---

## 3. Spätere Optimierungen (keine Blocker für Phase 1–4)

- **O-1 Syzygy 3-4-5-Steiner-Endspiel-Tablebases:** Nützlich für exakte Endspielanalyse und Suchbeschleunigung, aber erst nach Proxmox-Speicherplatz-Prüfung (Phase 2/6) zu ergänzen.
- **O-2 Eröffnungsbuch-Anreicherung & Plan-Tracking:** CC0-`lichess-org/chess-openings` reicht für V1; erweiterte Bauernhebel-Pläne (Konzept aus `StephanAkkerman/plans.py`) oder lokale CC0-Lichess-Explorer-Shards sind spätere Ausbaustufen.
- **O-3 Optionale Unterstützung von `daily` und `chess960`:** Bewusst ausserhalb V1; erfordert getrennte Daily-Clock-Auswertung und `UCI_Chess960`-Validierung.
- **O-4 Browser-WASM-Offloading für interaktive Varianten:** Erst ab Phase 5 sinnvoll, wenn interaktives Explorieren den Proxmox-Server nicht belasten soll (nur mit sauberer COOP/COEP-Prüfung und `Threads=1`-WASM-Befund).
- **O-5 Lokale menschliche Zugwahrscheinlichkeiten (Findability / Maia-Konzept):** Erst relevant, um objektive Engine-Qualität und praktische menschliche Erfolgschancen in Phase 4/7 empirisch zu trennen (Lizenzprüfung für Gewichte erforderlich — Maia-1-Gewichte stehen unter GPL-3.0).

---

## 4. Persönliche Forschungsfragen (Personal Improvement Engine – Phase 7)

*(Kein Implementierungsauftrag für Phase 0; dokumentiert als strategische Leitfragen für Datenmodell und spätere Trainingsauswertung in Phase 7.)*

1. **Warum ist das Blitz-Rating von `858` auf aktuell `471` gefallen?**
   - *Vorläufige empirische Spur aus der 29-Archiv-Inventur (noch unbewiesene Hypothese!):* Das höchste Blitz-Rating (`858`) trat bereits in der allerersten Blitz-Partie am `2023-02-15` (7 Tage nach Account-Erstellung am `2023-02-08`, vermutlich hohes Anfangs-RD/provisorisches Rating) auf, das Tief lag bei `391` am `2026-09-29`, danach leichter Anstieg auf `471` (`2026-12-08`). In Phase 7 muss sauber getrennt werden zwischen provisorischem Start-Effekt, Spielpausen (`2024`: nur 66 Partien), Zeitkontrollen-Wechsel (`300` vs. `180`) und echten technischen Fehlermustern!
2. **Welche Fehlermuster unterscheiden sich zwischen Bullet, Blitz und Rapid?**
   - Z. B. Anteil eingestellter Figuren (1-Zug-Blunder), taktischer Motive (Gabeln/Fesselungen/Grundreihe), verpasster Matts und Endspiel-Konversionsfehler je Modus.
3. **Welchen Einfluss haben Zeitdruck, Gegnerstärke und Spielsessions?**
   - Korrelation von Fehlerquote mit Restbedenkzeit (`clock_remaining_ms`), impulsiven Schnellzügen (`time_spent_ms < 3 s`), Gegner-Rating-Differenz sowie Session-Länge / Niederlagenserien (Tilt-/Ermüdungseffekte über `started_at_utc`/`ended_at_utc`).
4. **Welche Fehler verursachen den grössten Verlust an erwarteter Spielausbeute?**
   - Ranking der Fehlertypen nach **kumuliertem `clamped_expected_score_loss`** (nicht nur Häufigkeit!) in noch unentschiedenen Stellungen (`10 % <= Win% <= 90 %`), um die Trainingszeit auf die Punktebringer mit höchstem Hebel Richtung 1000 Elo zu fokussieren.
5. **Welche Trainingsmassnahmen reduzieren wiederkehrende Fehler tatsächlich?**
   - Messbare Vorher-/Nachher-Evaluation: Sinkt die Häufigkeit eines trainierten Fehlertyps in realen nachfolgenden Chess.com-Partien (über `training_attempts` vs. zeitlich nachfolgende `tactical_errors` je 100 unentschiedene Züge)?
