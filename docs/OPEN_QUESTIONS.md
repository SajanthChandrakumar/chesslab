# ChessLab – Offene Punkte, Blocker & Forschungsfragen

Dieses Dokument trennt strikt zwischen **echten Blockern** (nach Zielphase), **offenen technischen Forschungsfragen**, **späteren Optimierungen** und **persönlichen Forschungsfragen** der späteren Personal Improvement Engine (Phase 7).

---

## 1. Echte Blocker (nach Phase)

### 1.1 Blocker für Phase 1 (Data Acquisition) *(Phase 1 abgeschlossen)*
- **Erledigt:** Alle 5 offiziellen Endpunkte, alle 29 Archive von `sajanthinio` (`1'123` Partien / `70'365` Halbzüge), Python-3.12-`.venv`, Alembic-Migration `0001_phase1`, sequenzieller Sync mit `ETag`/`304`, PGN-Rekonstruktion und `pytest`-Suite sind umgesetzt und abgenommen.

### 1.2 Blocker für Phase 2 (Stockfish Analysis Core) *(Phase 2 lokal abgeschlossen)*
- **Erledigt (B-2.1):** Offizielle stabile **Stockfish 19** lokal auf Apple M5 installiert (`/opt/homebrew/bin/stockfish`, SHA-256 `4f75fb47...`), UCI-Abstraktion, Paired Root, Cache, Worker-Pool, Tests und Benchmark erfolgreich umgesetzt.
- **Teilweise geklärt / Verifikation vor Phase 6 offen (B-2.2 Proxmox-Ziel-VM-Audit):** Die Host-Hardware ist identifiziert (**HP ProDesk 400 G5 MT**, Intel Core i5-8500 6C/6T AVX2, 16 GB DDR4 RAM [Upgrade auf 32 GB möglich], 256 GB SSD + 1 TB HDD; Co-Tenancy mit Polar und ggf. Jarvis; vorläufige ChessLab-VM: 4 vCPUs, 4 GB RAM, 40 GB SSD, 3 × Stockfish-19 `x86-64-avx2` mit `Threads=1`, `Hash=64 MB`, Backups auf HDD). Weiterhin **unbestätigt und vor Phase 6 zwingend in der Ziel-VM zu verifizieren**: tatsächliche Proxmox-Auslastung, in der VM sichtbare CPU-Flags (`avx2` via CPU-Typ `host`) und empirische Stockfish-19-Performance (`stockfish bench` / `chesslab benchmark`). Kein Blocker für lokale Entwicklung in Phase 3/4.

### 1.3 Blocker für Phase 4 (Benchmark & Validation)
- **B-4.1 Begrenzte Chess.com-`accuracies`-Verfügbarkeit in Bullet:** Über alle 29 Archive besitzen nur **19 von 355 Bullet-Partien** (`5.35 %`) Chess.com-`accuracies` (Rapid: `51/214`, Blitz: `107/547`). Für den Chess.com-Accuracy-MAE-Vergleich ist daher ein eigenes Accuracy-Referenz-Subset nötig (oder gezieltes Auslösen von Chess.com Game Reviews für weitere Bullet-Partien), während das eigentliche schachliche Korrektheits-Benchmark unabhängig auf dem Validation-Oracle basiert.

### 1.4 Blocker für Phase 6 (Proxmox Deployment)
- **B-6.1 Lokale Docker-Installation / Proxmox-Container-Host:** `docker` ist lokal noch nicht installiert; Ziel-Netzwerk-/Zugriffsmodell auf Proxmox (reines LAN, WireGuard/Tailscale-VPN oder Reverse-Proxy mit TLS/Auth) muss vor Phase 6 festgelegt werden.

---

## 2. Offene technische Forschungsfragen (Phase 2–4)

- **F-1 Optimaler Node-Budget-Kompromiss (`Quick`/`Standard`/`Deep`/`Validation`):** Liefern `100k` / `500k` / `2M` / `10M+` Nodes auf realen 400–1200-Elo-Partien von `sajanthinio` den besten Trade-off zwischen Laufzeit, Blunder-Recall und Bewertungsstabilität?
- **F-2 `ucinewgame` allein vs. `ucinewgame` + `Clear Hash`:** *(Für Stockfish 19 auf Apple M5 empirisch beantwortet!)* Beide Varianten liefern 100 % bit-identische Ergebnisse (auch identisch zu frischem OS-Prozess); `ucinewgame` allein spart ~8 % Zeit (`400 ms` vs. `432 ms`). Auf der Linux-Proxmox-Zielplattform vor Phase 6 erneut per `benchmark` gegenprüfen.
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
