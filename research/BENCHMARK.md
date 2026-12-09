# ChessLab – Benchmark- & Validierungsspezifikation

Dieses Dokument definiert das verbindliche empirische Prüfverfahren für Phase 4 (und die Reproduzierbarkeitstests ab Phase 2). **Kein Bewertungsmodell und kein Suchbudget wird ohne gemessene Benchmark-Ergebnisse produktiv geschaltet.**

---

## 1. Empirische Machbarkeitsprüfung auf `sajanthinio`-Daten

Grundlage: Vollständige 29-Archiv-Inventur vom `2026-12-09` via [research/scripts/verify_chesscom_api.py](scripts/verify_chesscom_api.py) (`1'123` Partien gesamt, davon `1'115` V1-analysefähige Standard-Live-Partien in `bullet`, `blitz`, `rapid`; `7` `daily` und `1` `chess960` ausgeschlossen).

| Spielmodus | Live-Partien gesamt *(davon 1 Chess960 im Live-Bestand)* | Rating-Bereich (`sajanthinio`) | Davon mit Chess.com `accuracies` | Quote `accuracies` | Bewertung für 50/50/50-Vorschlag |
|---|---:|---|---:|---:|---|
| `bullet` | 355 | `287 – 757` | **19** | **5.35 %** | **50 Partien machbar für Engine-/Oracle-Benchmark**, **NICHT** als 50er-Chess.com-Accuracy-Benchmark! |
| `blitz` | 547 | `391 – 858` | **107** | **19.56 %** | **50+ Partien voll machbar** (sowohl Engine- als auch Chess.com-Accuracy-Benchmark) |
| `rapid` | 214 | `549 – 817` | **51** | **23.83 %** | **50 Partien machbar** (fast alle 51 Rapid-`accuracies` stammen aus 2023) |

> [!IMPORTANT]
> **Verbindliche Benchmark-Konsequenz:**
> Die vorgeschlagene Stichprobe von **150 Partien (50 Bullet + 50 Blitz + 50 Rapid)** ist für den **schachlichen Engine-/Oracle- und Klassifizierungs-Benchmark** vollständig machbar, darf aber **NICHT automatisch als vollständiger 50/50/50-Chess.com-Accuracy-Benchmark** betrachtet werden, da in der gesamten Historie von `sajanthinio` nur **19 Bullet-Partien** überhaupt Chess.com-`accuracies` enthalten!

---

## 2. Datensatz-Architektur & strikte Split-Hygiene

Um Data Leakage zu verhindern und **Übereinstimmung mit Chess.com** strikt von **tatsächlicher schachlicher Korrektheit** zu trennen, umfasst der Benchmark **vier getrennte Teil-Datensätze**:

### 2.1 Datensatz 1: Haupt-Spielstichprobe (`sajanthinio`, `N = 150` V1-Partien)
- **Zusammensetzung:** `50` Bullet + `50` Blitz + `50` Rapid (nur `rules == "chess"`, `ply_count >= 16`, stratifiziert über Rating-Bänder ~350–850 und Zeiträume 2023–2026).
- **Strikte Trennung auf Partieebene (60 / 40):**
  - **Kalibrierungs-Split (`N = 90`):** 30 Bullet + 30 Blitz + 30 Rapid (für Parameteranalyse, Schwellenwert-Erkundung, Suchbudget-Tuning).
  - **Hold-out-Test-Split (`N = 60`):** 20 Bullet + 20 Blitz + 20 Rapid (strikt gesperrt bis zur finalen Evaluation — keinerlei Parameter-Tuning auf dem Test-Split!).
- **Positions-Overlap-Kontrolle zwischen Kalibrierung und Test (Pflicht!):**
  - Da Spieler in wiederkehrenden Eröffnungen identische oder fast identische Stellungen spielen, werden vor der Auswertung alle 4-Feld-EPDs (`moves.epd_before`) zwischen Kalibrierungs- und Test-Split abgeglichen.
  - Jeder Benchmark-Report weist zwingend **beide** Auswertungen getrennt aus:
    1. **Vollständige Test-Partien** (realistische Spielverteilung)
    2. **EPD-disjunkte Nicht-Buch-Stellungen** (alle Test-Stellungen, deren 4-Feld-EPD **nicht** im Kalibrierungs-Split vorkommt — garantiert null Positions-Leakage!).
  - Zusätzlich wird die Quote überlappender Stellungen (`epd_overlap_rate`) explizit protokolliert.

### 2.2 Datensatz 2: Chess.com-Accuracy-Referenz-Subset
- Ausschliesslich Partien mit vorhandener Chess.com `accuracies` (ab `2023-01-01`, um CAPS2-Konsistenz zu wahren — alle `sajanthinio`-Partien stammen ab `2023-02`):
  - **Blitz:** bis zu `107` Partien (z. B. `60` Kalibrierung / `47` Hold-out-Test)
  - **Rapid:** bis zu `51` Partien (z. B. `30` Kalibrierung / `21` Hold-out-Test)
  - **Bullet:** alle `19` verfügbaren Partien (explizit als **kleine Stichprobe / indikativ** markiert: z. B. `10` Kalibrierung / `9` Test — keine Überinterpretation ohne zusätzliche Reviews!)
- **Explizite Deutungsregel:** Chess.com ist eine **Vergleichsreferenz**, **keine absolute Ground Truth** (interne Formel ist proprietär und ratingabhängig). Hohe Abweichung zu Chess.com allein disqualifiziert ein schachlich nachweisbar korrekteres Modell nicht.

### 2.3 Datensatz 3: Unabhängiges tiefes Engine-Oracle (`Validation`-Profil)
- **Zweck:** Messung der **tatsächlichen schachlichen Korrektheit** und Suchstabilität unabhängig von Chess.com.
- **Erstellung:** Alle Stellungen des Hold-out-Test-Splits (oder einer stratifizierten Teilmenge von mindestens `1'500` Nicht-Buch-Stellungen) werden mit dem `validation`-Profil (`10'000'000+` Nodes, `Threads = 1`, `cold_tt = true`, `UCI_ShowWDL = true`, `MultiPV = 2–3`, Paired Root Evaluation) ausgewertet.
- Dieses Oracle bildet die objektive Referenz für Blunder Precision/Recall, Classification Agreement und Budget-Konvergenz (`100k` vs. `500k` vs. `2M` vs. `10M+`).

### 2.4 Datensatz 4: Kuratierte schachliche Ground-Truth-Suites (`benchmarks/fixtures/`)
Kontrollierte, anonymisierte bzw. synthetische Teststellungen (versionierbar im Git-Repo):
1. **Taktische Teststellungen (`>= 60` Positionen):** Mindestens je 8–10 eindeutige, board-verifizierte Beispiele für hängende Figuren (mit/ohne Fesselung), Springergabeln, allgemeine Gabeln, absolute/relative Fesselungen, Spiesse, Doppel-/Abzugsangriffe, Grundreihenmatt, verzögerte Materialverluste und Negativbeispiele (normale Abtausche, scheinbare Gabeln mit Schach-Zwischenzug).
2. **Bekannte Matt- & Endspielstellungen (`>= 30` Positionen):** Matt in 1–5, verpasste Matts, verzögerte Matts, Patt-Fallen, unzureichendes Material, 50-Zug- & Wiederholungsremis, gewonnene/remisige Bauern- und Turmendspiele.
3. **Annotierte kritische Spielsituationen (`>= 15` Partien/Fragmente):** Klassische Opfer (z. B. Opera Game `10.Nxb5` & `16.Qb8+` als Brilliant vs. einfache Rücknahme/Abtausch als Nicht-Brilliant), einzige Züge (`Great`), verpasste Chancen (`Miss` vs. `Blunder`), Eröffnungsfallen (Test des Book-Blunder-Gates), kritische 400–1200-Elo-Situationen (anonymisiert).

---

## 3. Definition der 9 Pflicht-Metriken

| # | Metrik | Exakte Definition | Referenz |
|---:|---|---|---|
| 1 | **Blunder Precision** | $\frac{TP_{\text{blunder}}}{TP_{\text{blunder}} + FP_{\text{blunder}}}$ (Anteil erkannter Blunder, die im Oracle echte Blunder sind) | Validation-Oracle |
| 2 | **Blunder Recall** | $\frac{TP_{\text{blunder}}}{TP_{\text{blunder}} + FN_{\text{blunder}}}$ (Anteil echter Oracle-Blunder, die erkannt wurden) | Validation-Oracle |
| 3 | **Classification Agreement** | Exakte Übereinstimmung (`Exact Match %`) **und** gewichtete ordinale Übereinstimmung (Quadratisch gewichtetes Cohen's $\kappa$ über die Skala `best`→`blunder`) | Validation-Oracle |
| 4 | **Accuracy MAE** | Mittlerer absoluter Fehler $\frac{1}{N}\sum |\hat{A}_i - A^{\text{ref}}_i|$ — **getrennt ausgewiesen** gegen (a) Validation-Oracle und (b) Chess.com-Referenz-Subset | (a) Oracle, (b) Chess.com |
| 5 | **Tactical Precision** | Anteil der von Layer 3 gemeldeten `tactical_errors`, deren Motiv und Beweisvariante sowohl 100 % legal als auch schachlich korrekt sind (plus Recall auf der Taktik-Suite) | Taktik-Ground-Truth |
| 6 | **Analysis Stability** | (a) **Cold-TT-Reproduzierbarkeit:** Anteil identischer Bewertungen/Bestmoves bei wiederholtem Cold-TT-Lauf (`nodes_limit`). (b) **Budget-Stabilität:** Anteil Züge ohne Klassenwechsel und Median-`|\Delta E|` zwischen `Standard` und `Validation` | Wiederholter Lauf & Oracle |
| 7 | **Runtime** | Median & P95 Sekunden pro Partie und Millisekunden pro Stellung je Suchprofil (`quick`, `standard`, `deep`, `validation`) | Lokale & Proxmox-Messung |
| 8 | **CPU-Verbrauch** | Durchschnittliche & Peak-CPU-Auslastung (Kerne / %) sowie `nps` pro Worker-Prozess | Lokale & Proxmox-Messung |
| 9 | **RAM-Verbrauch** | RSS Peak & Median gesamt (Python + N× Stockfish-Prozesse + SQLite) | Lokale & Proxmox-Messung |

---

## 4. Experimentelles Prüfprotokoll für Suchbudgets

Die vorgeschlagenen Suchbudgets (`Quick: 100k`, `Standard: 500k`, `Deep: 2M`, `Validation: 10M+` Nodes) werden als **Hypothesen** empirisch geprüft:
1. **Reproduzierbarkeits-Gate (Phase 2):** 20 repräsentative Stellungen 3× hintereinander im Cold-TT-Modus (`Threads = 1`, `go nodes N`) laufen lassen → Prüfung auf 100 % identische `nodes_searched`, `score_cp`/`score_mate`, `wdl` und `best_move_uci`; Vergleich `ucinewgame` allein vs. `ucinewgame` + `Clear Hash` (Laufzeit vs. Identität).
2. **Budget-Sweep (Phase 4):** Vergleich `100k` vs. `500k` vs. `2M` (plus adaptiv `100k → 2M` nur auf kritischen Zügen) gegen `10M+` Validation-Oracle auf dem Kalibrierungs-Split bezüglich Blunder F1, Mate-Recall, Rate an `is_time_capped`, Runtime und RAM.
3. **Modell-Vergleich (Phase 4):** Alle Modelle (A, B, C1, C2, D1–D3) werden auf identischen Layer-1-`evaluations` gerechnet — null Stockfish-Mehrkosten für Modellvergleiche!

---

## 5. Vorab definierte Abnahmekriterien (vor Modell-Optimierung festgelegt!)

Ein Bewertungsmodell + Suchprofil-Paar gilt in Phase 4 erst dann als **produktionsreif**, wenn es auf dem **Hold-out-Test-Split** (und EPD-disjunkten Nicht-Buch-Stellungen) folgende Mindestkriterien erfüllt:

### Harte Pflicht-Gates (müssen zu 100 % erfüllt sein)
- **Legalitäts-Invariante (Layer 3):** `100.0 %` aller generierten Beweis- und Coaching-Varianten bestehen den `chess.Board`-Legalitätscheck.
- **Terminal- & Matt-Regression:** `100.0 %` Pass-Rate auf der Matt-/Terminal-Fixture-Suite (0 Fehler bei Checkmates, Patt, Wiederholung, `mate 0`-Vermeidung).
- **Cold-TT-Reproduzierbarkeit (nicht time-capped):** `100.0 %` identische Bewertungen bei wiederholtem Single-Thread-Cold-TT-Lauf (`stop_reason == 'nodes_limit'`).
- **Keine stille Verlust-Verfälschung:** `100.0 %` unveränderte Persistenz negativer `raw_expected_score_loss`-Werte.

### Quantitative Zielschwellen auf dem Hold-out-Test-Split *(vor Kalibrierung fixiert)*
- **Blunder Precision (vs. Validation-Oracle):** `>= 0.90`
- **Blunder Recall (vs. Validation-Oracle):** `>= 0.90`
- **Ordinale Classification Agreement (Quadratic Weighted $\kappa$ vs. Validation-Oracle):** `>= 0.85`
- **Accuracy MAE (vs. Validation-Oracle):** `<= 2.5` Prozentpunkte
- **Accuracy MAE (vs. Chess.com-Referenz-Subset, informativ/sekundär für Blitz & Rapid):** dokumentiert mit Zielbereich `<= 6.0` Prozentpunkte *(unter expliziter Berücksichtigung, dass Chess.com nicht Ground Truth ist; Bullet mit N=19 nur indikativ)*
- **Tactical Precision (Layer 3 auf Taktik-Suite):** `>= 0.90` (hohe Präzision hat Vorrang vor Recall: lieber keine Coaching-Behauptung als eine falsche!)
- **Rate an `movetime_cap`-Abbrüchen im Standard-Profil:** `< 2.0 %` der Stellungen
- **Ressourcen-Budget:** Innerhalb der im Proxmox-Hardware-Audit ermittelten CPU- und RAM-Grenzen (Ziel: Standard-Analyse einer 40-Zug-Partie praxistauglich im Hintergrund-Worker ohne Beeinträchtigung des Hosts).
