# ChessLab – Technische Spezifikation

Dieses Dokument definiert die funktionalen und nicht-funktionalen Anforderungen an ChessLab. Alle offenen Parameter (Suchbudgets, Schwellenwerte, Performance-Ziele) sind ausdrücklich als **empirisch zu prüfende Hypothesen** gekennzeichnet und werden erst in Phase 4 finalisiert.

---

## 1. Projektziel & Scope-Abgrenzung

### 1.1 Primärziel
Eigenständige, kostenlose, selbst gehostete Analyse- und Trainingsplattform zur messbaren Spielstärkesteigerung von `sajanthinio` auf **1000 Elo in Bullet, Blitz und Rapid** auf Chess.com — **ohne kostenpflichtige KI-APIs**.

### 1.2 Verbindliche Scope-Grenze für Analysis Engine V1
- **Analysierbare Partien (V1):** Ausschliesslich **abgeschlossene Standard-Schachpartien** (`rules == "chess"`) in den Spielmodi **`bullet`**, **`blitz`** und **`rapid`** mit gültigem, rekonstruierbarem PGN (`ply_count >= 1`).
- **Importierbare, aber in V1 nicht automatisch analysierte Partien:**
  - `daily`-Partien (7 Partien bei `sajanthinio`; abweichende `[%clk]`-Semantik: verbrauchte statt verbleibende Zeit)
  - Schachvarianten wie `chess960` (1 Partie bei `sajanthinio`; abweichende `initial_setup`/Rochade-Regeln)
  - Partien mit ungültigem/nicht parsbarem PGN oder 0 Zügen
- **Pflichtregel:** Solche Partien werden mit unveränderten Rohdaten importiert, aber explizit mit `analysis_eligible = false` und einem strukturierten `ineligible_reason` markiert. Sie dürfen **niemals unbemerkt durch die Standard-Analyse-Pipeline laufen**.
- **Ungewertete Standard-Live-Partien (`rated == false`):** Werden importiert und sind grundsätzlich analysierbar (`analysis_eligible = true`), werden in Rating- und Benchmark-Auswertungen jedoch explizit über `rated` filterbar gehalten.

---

## 2. Dreischichtige Analysearchitektur (Layer 1–3)

### Layer 1: Engine Evaluation (Objektive Rohdaten)
- Speichert **unveränderte Stockfish-Ergebnisse** je ausgewerteter Stellung und Suchlauf.
- **Pflicht-Metadaten zur Engine-Reproduzierbarkeit:**
  - `engine_name`, `engine_version` (UCI `id name`)
  - `engine_binary_sha256` (SHA-256 des ausgeführten Stockfish-Binaries)
  - `nnue_file`, `nnue_sha256` (oder UCI-Option `EvalFile` + Hash)
  - `platform_arch` (OS, CPU-Architektur, ggf. ISA-Hinweis)
  - `threads` (Baseline: `1`), `hash_mb`, `syzygy_enabled`
  - `search_profile` (`quick` | `standard` | `deep` | `validation`), `node_budget`, `depth_limit`, `movetime_cap_ms`, `multipv`, `cold_tt` (`true`/`false`)
  - **Tatsächliche Suchausgabe:** `nodes_searched`, `depth_reached`, `seldepth`, `time_ms`, `tbhits`, `hashfull`, `stop_reason` (`nodes_limit` | `depth_limit` | `movetime_cap` | `mate_found` | `terminal` | `error`)
  - **Bewertung & Varianten:** `score_cp` (oder `NULL`), `score_mate` (oder `NULL`), `is_terminal`, `terminal_result`, `wdl_win`, `wdl_draw`, `wdl_loss` (per mille via `UCI_ShowWDL = true`), `best_move_uci`, `pv_uci` (vollständige Hauptvariante), `multipv_rank`, `eval_scope` (`root_best` | `root_played_searchmoves` | `post_move` | `mate_hunt`).
- **Verbindliche Qualitätsregeln Layer 1:**
  - **Vollständige Zughistorie:** Stellungen werden Stockfish über `position startpos moves ...` (bzw. `position fen <initial_setup> moves ...`) übergeben, sodass dreifache Stellungswiederholung und 50-Zug-Regel korrekt bewertet werden.
  - **Terminal-Kurzschluss:** Schachmatt, Patt, unzureichendes Material, automatische 50-Zug-/75-Zug- und Wiederholungsremis werden vor Stockfish per `python-chess` abgefangen (kein Stockfish-Aufruf, kein mehrdeutiges `score mate 0`).
  - **Bound-Filterung:** UCI-`info`-Zeilen mit `lowerbound` oder `upperbound` werden niemals als finale exakte Bewertung akzeptiert.
  - **Abbruchkennzeichnung:** Durch `movetime_cap_ms` vorzeitig gestoppte Suchen werden zwingend mit `stop_reason = "movetime_cap"` und `is_time_capped = true` markiert; es wird keine Deterministik für zeitbegrenzte oder nicht getestete Läufe behauptet.
  - **Cold-TT-Semantik für Paired Root Evaluation:** Siehe Abschnitt 3.2.

### Layer 2: Move Quality (Versionierte Bewertungsableitung)
- Berechnet Zugqualität **ausschliesslich aus gespeicherten Layer-1-Daten** (plus Board-Zustand aus `moves`) unter einer expliziten `model_version`. Ein neues Bewertungsmodell darf niemals erneute Stockfish-Läufe erzwingen, sofern alle benötigten Rohdaten vorliegen.
- **Strikte 4-Ebenen-Trennung der Bewertungsgrössen:**
  1. **Objektive Engine-Bewertung:** `score_cp` / `score_mate` (beide Seiten normalisiert auf Weiss-POV und Zugspieler-POV)
  2. **Engine-WDL:** Stockfish-natives `(W, D, L)` aus `UCI_ShowWDL`
  3. **Expected Score:** Kontinuierlicher Erwartungswert `E ∈ [0, 1]` bzw. `Win% ∈ [0, 100]` (z. B. Lichess-Logistik oder `(W + D/2) / 1000`)
  4. **Praktische menschliche Erfolgschancen:** Rating-abhängige Spielstärke-/Findability-Dimension (erst in späteren Phasen / Modell E; strikt getrennt von objektiver Engine-Qualität!)
- **Rohwerte vs. gekappte Verlustwerte (Verbindlich):**
  - Rohe, vorzeichenbehaftete Differenzen (`raw_cp_delta`, `raw_win_pct_delta`, `raw_expected_score_delta`) werden **unverändert gespeichert**.
  - **Negative Bewertungsverluste** (d. h. der gespielte Zug bewertet nach Suche besser als die vorherige Root-Schätzung, z. B. durch Suchhorizont-Effekte) werden **nicht stillschweigend auf `0` überschrieben**; stattdessen werden sie mit `is_negative_loss = true` gekennzeichnet, und abgeleitete Metriken (`clamped_expected_loss = max(0, raw_expected_loss)`) transparent daneben gespeichert.
- **Zugklassifizierungen (Ziel-Kategorien):**
  - Kernkategorien: `best`, `excellent`, `good`, `inaccuracy`, `mistake`, `blunder`
  - Sonderkategorien (regelgebunden): `brilliant`, `great`, `book`, `miss`, `forced`, `uncertain`
- **Sonderfall-Spezifikation (Details in [research/EVALUATION.md](../research/EVALUATION.md)):**
  - **Gleichwertige Züge (Multi-Best):** Mehrere Züge mit Verlust `≈ 0` (innerhalb Rauschschwelle) dürfen nicht willkürlich abgestraft werden; `great` darf bei gleichwertigen Alternativen nicht auslösen.
  - **Suchinstabilität (`uncertain`):** Stark schwankende Bewertungen zwischen Quick- und Deep-Pass, zeitlimitierte Abbrüche (`is_time_capped = true`) in kritischen Zonen oder unaufgelöste Bound-Zustände werden als `uncertain` markiert statt Scheingenauigkeit vorzutäuschen.
  - **Book-Blunder-Gate:** Ein Zug aus einem CC0-Eröffnungsbuch wird nur als `book` klassifiziert, wenn er keinen schweren Verlust verursacht (z. B. kein Verlust `>= inaccuracy`-Schwelle und kein erzwungenes Matt zulässt).
  - **Matt & entschiedene Stellungen:** Eigene Übergangsregeln (Mate→Mate, Mate→CP, CP→Mate) und Schutz gegen Sigmoid-Sättigung bei `+10 → +7` vs. `+1 → -2`.
- **Accuracy & Spielzusammenfassung:** Pro Zug und pro Partie (getrennt für Weiss/Schwarz sowie nach Spielphasen Opening/Middlegame/Endgame), unter dokumentierter Behandlung von `book`- und `forced`-Zügen.

### Layer 3: Coaching Intelligence (Belegbare Fehler- & Musteranalyse)
- **Oberstes Prinzip:** Keine halluzinierten Erklärungen, keine ungesicherte KI-Prosa. Jede erkannte Ursache muss direkt am Brett oder durch eine **vollständig legale, geprüfte Zugvariante** (`chess.Board`) nachweisbar sein.
- **Erkennbare taktische und strategische Fehlerkategorien (V1–V2):**
  - Eingestellte / ungenügend verteidigte Figuren (mit fesselungsbewusster Static Exchange Evaluation, SEE)
  - Verzögerte Figurenverluste entlang der Widerlegungsvariante (mehrzügige PV-Prüfung)
  - Springergabeln und allgemeine Gabeln (`>= 2` wertvolle/ungedeckte Ziele)
  - Absolute und relative Fesselungen (Pins) sowie Spiesse (Skewers)
  - Doppelangriffe und Abzugsangriffe (Discovered Attacks)
  - Verpasste Mattchancen und zugelassene Mattdrohungen / Grundreihenschwäche
  - Übersehene gegnerische Drohungen (Null-Move-/Widerlegungs-Check)
  - Zeitmanagement-Muster (Zeitnot-Fehler, impulsive Schnellfehler, überlange Bedenkzeit auf offensichtlichen Zügen — nur für Live-Partien mit verbleibender Uhrzeit!)
  - Wiederkehrende persönliche Fehlermuster über Partien, Spielphasen, Eröffnungen und Spielmodi hinweg (gefiltert nach unentschiedenen Stellungen, damit Garbage-Time-Endspiele keine Muster verzerren)

---

## 3. Adaptive Stockfish-Analyse & Reproduzierbarkeit

### 3.1 Experimentelle Suchprofile *(Hypothesen — empirisch in Phase 2/4 zu prüfen)*

| Profil | Ziel-Knoten (`nodes`) | Sicherheits-`movetime`-Cap | MultiPV | Einsatzweck |
|---|---:|---:|---:|---|
| `quick` | `100'000` | `3'000 ms` | `1` | Schnelle Erstanalyse aller Züge einer Partie |
| `standard` | `500'000` | `10'000 ms` | `1` (selektiv `2`) | Standard-Partieanalyse & Paired Root Evaluation |
| `deep` | `2'000'000` | `25'000 ms` | `2` | Kritische, instabile oder taktisch scharfe Stellungen |
| `validation` | `10'000'000+` | `120'000 ms` | `2–3` | Unabhängiges Benchmark-Oracle (Phase 4) |

*(Hinweis: Alle Knoten- und Zeitkappen-Werte sind Ausgangshypothesen. Die tatsächliche Rechenzeit und Stabilität werden in Phase 2/4 lokal und auf Proxmox gemessen.)*

### 3.2 Paired Root Evaluation & Cold-TT-Semantik
- **Problem der naiven Vorher-/Nachher-Analyse:** Vergleicht man `eval(pos_before)` direkt mit `-eval(pos_after)` aus getrennten Suchen, entsteht ein systematischer 1-Ply-Horizontversatz (plus asymmetrische Hash-Vorwärmung), der Phantom-Verluste und negative Loss-Artefakte erzeugt.
- **ChessLab-Verfahren (Paired Root Evaluation):**
  1. Für jede Stellung `i` wird eine Root-Suche (`best_move`, `root_eval`, `root_wdl`) mit vollständiger Zughistorie durchgeführt.
  2. Weicht der tatsächlich gespielte Zug `played_move` vom `best_move` ab (oder liegt eine kritische/instabile Stellung vor), wird aus **derselben Ausgangsstellung `i`** eine gepaarte, auf den gespielten Zug eingeschränkte Suche (`go nodes N searchmoves <played_move>`) unter **identischem Suchbudget** ausgeführt.
  3. **Cold-TT-Semantik:** Für reproduzierbare Paired Root Evaluations und Validation-Läufe wird vor der jeweiligen Suche der Hash-Zustand deterministisch zurückgesetzt (`ucinewgame` + `isready`; ob zusätzliches `Clear Hash` nötig ist oder Overhead erzeugt, wird in Phase 2 per Reproduzierbarkeitstest verifiziert).
  4. **Selektive Vertiefung (Adaptivität):**
     - Pass 1 (`quick` oder `standard`, `MultiPV = 1`): Bewertung aller Züge.
     - Kritische Kandidaten (grosser Score-Sprung, möglicher `brilliant`/`great`/`miss`, hohe Score-Differenz zwischen `root` und `post_move`, oder `cp >= +300` für möglichen Matt-Fund) werden in Pass 2 gezielt mit höherem Budget (`deep`) bzw. `MultiPV = 2` (oder `root_moves`-Ausschluss für den zweitbesten Zug) nachanalysiert.
  5. **Deterministik-Vorbehalt:** Reproduzierbarkeit wird ausschliesslich für `Threads = 1`, `cold_tt = true` und `stop_reason == "nodes_limit"` erwartet und **erst nach bestandenen automatisierten Reproduzierbarkeitstests** als verifiziert markiert.

---

## 4. Datenimport & Datenqualität (Zusammenfassung)

Details im vollständigen Vertrag [docs/API_CONTRACT.md](API_CONTRACT.md) und Schema [docs/DATA_MODEL.md](DATA_MODEL.md):

- **Kanonische Quelle:** Chess.com JSON-Endpunkt `/pub/player/{username}/games/{YYYY}/{MM}` (nicht `/pgn`, da `/pgn` Metadaten verliert und rückwärts sortiert ist).
- **Sequenziell & höflich:** Strikte Einzelrequests mit `User-Agent`, `Accept-Encoding: gzip`, `If-None-Match` (`ETag` → `304`), exponentiellem Backoff bei Fehlern.
- **Unveränderte Rohdaten:** Original-JSON und Original-PGN werden unverändert gespeichert; alle abgeleiteten Felder dokumentieren ihre Herkunft (`derived_from`).
- **Rekonstruktion aus PGN:** Jede Brettstellung der Partie wird schrittweise aus `initial_setup` (Standard-Start-FEN bei `rules == "chess"`) und den Zügen des PGN rekonstruiert — nicht blind aus dem historischen `fen`-Feld.
- **Fehlertoleranz:** Unbekannte `result`-Codes, fehlende optionale Felder (`accuracies`, `start_time`, `eco`, `uuid`), umbenannte/gelöschte Gegner (`x-<id>` vs. `[Termination]`), leere Monatsarchive (`2026/06`) und ungültige PGNs dürfen den Sync nicht abbrechen.

---

## 5. Trainings- & Personal-Improvement-Anforderungen (Phase 7)

Die Trainingskomponente wird erst nach validierter Analysequalität umgesetzt (Phase 7), ihre Datenbedarfe werden aber bereits im Datenmodell (`tactical_errors`, `training_puzzles`, `training_attempts`) vorbereitet:

- Automatische Generierung persönlicher Aufgaben aus eigenen `mistake`/`blunder`/`miss`-Stellungen (Deduplizierung über 4-Feld-EPD-Hash)
- Spaced Repetition (Intervallwiederholung mit nachvollziehbarer Erfolgshistorie)
- Live-Verifikation alternativer korrekter Züge (damit gleichwertige gute Züge nicht fälschlich als falsch gewertet werden)
- **Messung der Trainingswirksamkeit:** Vorher-/Nachher-Vergleich der Fehlerraten je Fehlertyp und Spielmodus, getrennt nach unentschiedenen Stellungen, zur Beantwortung der persönlichen Forschungsfragen in [docs/OPEN_QUESTIONS.md](OPEN_QUESTIONS.md#4-persönliche-forschungsfragen-personal-improvement-engine--phase-7).

---

## 6. Nicht-funktionale Anforderungen

- **Datenschutz & Sicherheit:** Lokaler/selbst gehosteter Betrieb, keine Datenweitergabe an Dritt-KI-APIs, keine persönlichen Rohdaten im Git-Repository.
- **Nachvollziehbarkeit:** Jede Zahl in der UI muss bis auf die zugrunde liegende `analysis_run_id`, `evaluation_id`, `engine_binary_sha256` und `model_version` rückverfolgbar sein.
- **Wartbarkeit & Testbarkeit:** Modulare Python-Pakete, strikte Typisierung, automatisierte `pytest`-Tests (inkl. Fake-Engine-Tests für schnelle CI und echte Stockfish-Integrationstests), GitHub Actions CI.
- **Ressourcenschutz:** Begrenzte CPU-/RAM-Nutzung im Worker-Pool, Crash-Recovery, keine unkontrollierten parallelen Stockfish-Instanzen.
