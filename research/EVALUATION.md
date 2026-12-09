# ChessLab – Mathematische Bewertungsgrundlage & Modellvergleich (Modelle A–E)

Dieses Dokument spezifiziert die mathematische Bewertungsgrundlage von ChessLab, trennt die 4 Bewertungsdimensionen strikt voneinander, vergleicht die **Modelle A bis E** und definiert die exakte Behandlung sämtlicher Sonderfälle.

**Grundprinzip:** Das endgültige produktive Bewertungsmodell wird **nicht** nach Bauchgefühl gewählt, sondern in Phase 4 empirisch anhand des Benchmarks in [research/BENCHMARK.md](BENCHMARK.md) bestimmt. Eine exakte Reproduktion der nicht-öffentlichen internen Chess.com-Formel wird ausdrücklich **nicht** behauptet.

---

## 1. Strikte 4-Ebenen-Trennung der Bewertungsgrössen

Um Modellfehler, Skalenkonflikte und falsches Coaching zu verhindern, trennt ChessLab vier Ebenen sauber:

| Ebene | Grösse | Quelle / Bedeutung | Persistenz-Schicht |
|---|---|---|---|
| **1. Objektive Engine-Bewertung** | `score_cp` (Centipawns) / `score_mate` (Züge bis Matt) | Unveränderter Stockfish-Output (auf Weiss- und Zugspieler-POV normiert) | Layer 1 (`evaluations`) |
| **2. Engine-WDL** | `(W, D, L)` in Promille (`W + D + L = 1000`) | Stockfish-natives `UCI_ShowWDL = true` (LTC-Selbstspiel-Kalibrierung, materialabhängig in SF17–SF19) | Layer 1 (`evaluations`) |
| **3. Expected Score** | $E \in [0, 1]$ bzw. $\text{Win\%} \in [0, 100]$ | Kontinuierliche Transformation von Ebene 1 oder 2 in erwartete Partieausbeute | Layer 2 (`classifications`) |
| **4. Praktische menschliche Erfolgschancen** | Rating-abhängige Win-/Findability-Wahrscheinlichkeit | Empirische Spielstärke-Skalierung (z. B. 400–1200 Elo; wie schwer ist der Zug für Menschen?) | Später Phase 4/7 (Modell E / Coaching) |

**Wichtige Stockfish-19-Erkenntnis (verifiziert aus `official-stockfish/Stockfish` `feb944e2`):**
Seit SF17 existiert kein statisches `NormalizeToPawnValue` mehr. Stattdessen skaliert Stockfish `cp = round(100 * v / a(material))` über versionsspezifische kubische Polynome (`as`, `bs`), sodass `+100 cp` stets exakt 50 % LTC-Engine-Gewinnwahrscheinlichkeit entspricht — dabei verändert sich die CP-Skala in klaren Gewinnstellungen zwischen Releases (`Ginzoh` beobachtete ~1.3× höhere CPs von SF18 zu SF19). Durch Speichern von **sowohl** `score_cp`/`score_mate` **als auch** nativem `(W, D, L)` bleibt Layer 1 robust gegenüber Stockfish-Upgrades.

---

## 2. Vergleich der Bewertungsmodelle A–E

### Modell A: Klassischer Centipawn Loss (CPL)
- **Formel:** $\text{raw\_cp\_loss} = \text{cp}_{\text{best}} - \text{cp}_{\text{played}}$ (Zugspieler-POV, oft mit Cap bei `±1000 cp`).
- **Typische Referenz:** `StephanAkkerman/chess-game-analyzer` (`Inaccuracy >= 50`, `Mistake >= 100`, `Blunder >= 300`).
- **Stärken:** Maximal einfach, direkt interpretierbar, sehr sensitiv auf Materialverluste in bereits entschiedenen Stellungen (`+10 → +7` = `300 cp`).
- **Schwächen:** Nicht kontextsensitiv — behandelt `+10.0 → +7.0` (immer noch klar gewonnen) identisch wie `+1.0 → -2.0` (Gewinnstellung in Verlust gedreht). Bei 400–1000 Elo extrem anfällig für verzerrte ACPL-Werte durch einzelne Matt- oder Endspiel-Ausreisser.
- **Rolle im Benchmark:** Untere Baseline (Kontrollmodell).

### Modell B: Lichess Win% & Lichess Accuracy
- **Formeln (verifiziert aus `scalachess` & `lila/AccuracyPercent.scala`):**
  - $\text{Win\%}(cp) = 50 + 50 \cdot \left(\frac{2}{1 + \exp(-0.00368208 \cdot \operatorname{clamp}(cp, -1000, 1000))} - 1\right) = \frac{100}{1 + \exp(-0.00368208 \cdot cp_{\text{clamped}})}$
  - $\text{Acc}_{\text{move}}(\Delta W) = \operatorname{clamp}_{[0, 100]}\!\left(103.1668 \cdot \exp(-0.04354 \cdot \max(0, \Delta W)) - 3.1669 + 1\right)$
  - Spiel-Accuracy: 50/50-Mittel aus volatilitätsgewichteter Accuracy (Sliding-Window Populations-Stdev in `[0.5, 12.0]`) und harmonischer Accuracy (Floor `1.0`).
  - Lichess `Advice.scala`-Schwellen: `Inaccuracy >= 5 %`, `Mistake >= 10 %`, `Blunder >= 15 %` Win%-Verlust (keine positiven Kategorien `Best`/`Excellent`/`Good`/`Brilliant`/`Great`/`Miss`).
- **Stärken:** Vollständig transparent, mathematisch gut verstanden, bestraft spielentscheidende Schwünge (`+1 → -2`) deutlich stärker als Sättigungs-Schwünge (`+10 → +7`).
- **Schwächen:** Kalibriert auf **2300-Elo-Lichess-Partien** (für 400–1000 Elo möglicherweise zu steil in kritischen Phasen); `Blunder >= 15 %` ist strenger als Chess.com (`>= 20 %`); starke Sigmoid-Sättigung über `±600 cp` kann grobes Verschenken in gewonnenen Stellungen verdecken; `+1`-Bonus und Volatilitätsgewichtung weichen systematisch von Chess.com-Accuracy ab.

### Modell C: Expected Score (Lichess Win% *oder* Stockfish WDL) + Chess.com-inspirierte Schwellenwerte & Guards
Zwei klar definierte Untervarianten für den Phase-4-Benchmark:
- **Modell C1 (Logistische Win%-Basis):** Lichess-Sigmoid (`0.00368208`) → Expected Points Loss $\Delta E \in [0, 100]$ Prozentpunkte.
- **Modell C2 (Stockfish-WDL-Basis):** Natives $E_{\text{WDL}} = \frac{W + 0.5 \cdot D}{1000} \cdot 100$ aus `UCI_ShowWDL = true` *(Hinweis: auch die Stockfish-WDL-Metrik ist versionsabhängig kalibriert und löst CP-Skalierungsunterschiede zwischen Versionen nicht automatisch vollständig; ein empirischer Vergleich gegen C1 erfolgt erst in Phase 4!)*.
- **Basis-Schwellenwerte (Chess.com-Referenz, [support.chess.com](https://support.chess.com/en/articles/8572705-how-are-moves-classified-what-is-a-blunder-or-brilliant-etc)):**
  - `best`: Top-Engine-Zug (oder $\Delta E = 0$)
  - `excellent`: $0 < \Delta E \le 2$ Prozentpunkte
  - `good`: $2 < \Delta E \le 5$ Prozentpunkte
  - `inaccuracy`: $5 < \Delta E \le 10$ Prozentpunkte
  - `mistake`: $10 < \Delta E \le 20$ Prozentpunkte
  - `blunder`: $\Delta E > 20$ Prozentpunkte
- **Erforderliche Guards gegen bekannte Sigmoid-/WDL-Blindspots:**
  - Explizite Matt-Übergangsregeln (nicht nur Sigmoid-Differenz)
  - Guard gegen Wegwerfen grosser Vorteile in Sättigungszonen (z. B. `raw_cp_loss >= 300` bei noch gewonnenem Brett)
  - Guard gegen Hineinlaufen in kurzes Matt aus schlechter Stellung (`allowsMate`-Floor)
- **Stärken:** Verbindet transparente, nachvollziehbare Mathematik mit intuitiven 6-Stufen- + Sonderkategorien; C2 nutzt direkt Stockfishs WDL-Ausgabe als zusätzliches Benchmark-Signal neben CP.
- **Offene Frage (in Phase 4 zu messen):** Wie verhalten sich C1 vs. C2 bei 400–1200 Elo gegen das tiefe Validation-Oracle und die Chess.com-Referenz?

### Modell D: Open-Source-Referenzmodelle (als Benchmark-Vergleichskandidaten)
Im Benchmark (Phase 4) werden zentrale, sauber re-implementierte Varianten aus dem Referenzaudit mitgemessen:
- **D1 (`T-Julsgaard`-Stil):** Logistik mit flacherer Steigung ($\alpha = 0.21368$ pro Bauer) + exponentielle Zug-Quality $100 \cdot e^{-21.427 \cdot \Delta E}$, ungewichtetes Mittel (exkl. Forced).
- **D2 (`Ginzoh`-Stil):** `effectiveLoss` mit CP-Floor in entschiedenen Stellungen (`4 %` je Bauer) + `MATED_ACCURACY_CAP = 80` + arithmetisches Mittel.
- **D3 (`TxClaudes`-Stil):** 4-Fälle-Matt-Übergangstabelle (`hopeless_cp`, `easy_mate_shortened`) + `accuracy_decay = 0.055` + Volatilitäts-/Harmonisches Mittel.

### Modell E: Empirisch kalibriertes ChessLab-Modell *(ab Phase 4)*
- Wird **erst nach** Auswertung von A, B, C1, C2 und D auf dem **Kalibrierungs-Split** entwickelt und auf dem strikt getrennten **Hold-out-Testset** validiert.
- Trennt ausdrücklich:
  - **Objektive Zugqualität** (Paired Root Evaluation, Engine-WDL / Expected Score, Board-verifizierte Matt- und Opferregeln)
  - **Praktische menschliche Dimension (später Phase 7):** optionales Rating-Kontextmodell (400–1200 Elo) für realistisches Training und Fehlerpriorisierung, ohne die objektive Engine-Bewertung zu verfälschen.

---

## 3. Verbindliche Spezifikation der Evaluation Quality & Sonderfälle

### 3.1 Negative Evaluation-Loss-Werte (Verbindliche Regel)
Ein negativer Bewertungsverlust ($\text{raw\_loss} < 0$, also `score(played) > score(root_best)`) entsteht in der Praxis, wenn die Suche für den gespielten Zug tiefer sieht als die vorherige Root-Suche (Horizonteffekt) oder ein Suchknotenbudget unterschiedlich auflöst.
- **Speicherpflicht:** `raw_cp_loss` und `raw_expected_score_loss` werden **immer unverändert mit negativem Vorzeichen** gespeichert — **niemals stillschweigend auf `0` kappen**.
- **Transparente Ableitung:**
  - `is_negative_loss = (raw_expected_score_loss < 0) OR (raw_cp_loss < 0)`
  - `clamped_expected_score_loss = max(0.0, raw_expected_score_loss)` wird für Klassifizierung und Accuracy verwendet.
  - **Instabilitätssignal:** Überschreitet ein negativer Verlust eine Schwelle (z. B. `raw_expected_score_loss <= -0.05` bzw. `-5` Prozentpunkte), triggert die adaptive Engine (Phase 2) eine **Vertiefung (`deep`)** aus derselben Ausgangsstellung (Paired Root), oder markiert den Zug bei fortbestehender Diskrepanz als `uncertain` (`uncertainty_reason = 'negative_loss_spike'`).

### 3.2 `lowerbound` / `upperbound` & Suchinstabilität (`uncertain`)
- **UCI-Bounds:** `info`-Zeilen mit `lowerbound` oder `upperbound` werden im Engine-Parser verworfen und dürfen niemals als finale Bewertung in `evaluations` landen.
- **Wann wird `uncertain` gesetzt?**
  1. `stop_reason == 'movetime_cap'` (`is_time_capped = true`) in einer nicht-trivialen Stellung (oder wenn das erreichte Knotenziel deutlich unter dem Budget liegt)
  2. Signifikante Bewertungsdrift zwischen Quick- und Deep-Pass trotz identischer Ausgangsstellung
  3. Unaufgelöster negativer Verlust-Spike (`raw_expected_score_loss <= -0.05`) nach Nachanalyse
  4. Fehlende exakte Bewertung (`stop_reason == 'error'`)
- `uncertain`-Züge werden in UI und Benchmarks transparent ausgewiesen und verzerren keine Trainings-Prioritäten.

### 3.3 Terminalstellungen & Mattbewertungen
- **Terminal-Kurzschluss vor Stockfish:**
  - Schachmatt: exakter deterministischer Score (`is_terminal = 1`, `terminal_type = 'checkmate_white_wins' | 'checkmate_black_wins'`, `expected_score = 1.0 / 0.0` für Sieger/Verlierer — **niemals** Stockfish-`score mate 0`!).
  - Remis (Patt, unzureichendes Material, 75-Zug-/50-Zug-Remis, 5-fache/3-fache Wiederholung): `is_terminal = 1`, `score_cp = 0`, `expected_score = 0.5`.
- **4-Fälle-Matt-Übergangslogik (Konzept aus `lila` + `TxClaudes` + `T-Julsgaard`):**
  1. **Mate → Mate (Angreifer):** Matt in Verlust gedreht → `blunder`; Matt gehalten/verkürzt → `best`/`excellent`; Matt deutlich verzögert (`>= 3` Züge langsamer) → Abstufung (`good`/`inaccuracy`, niemals `brilliant`).
  2. **Mate → Mate (Verteidiger):** Matt entkommen → `best`; sonst Bewertung danach, ob ein langes Matt unnötig in ein triviales Kurzmatt (`<= 3` Züge) verkürzt wurde.
  3. **Mate → CP (Angreifer verpasst Matt):** Je nach Restvorteil abgestuft (`>= +800 cp` `good`/`inaccuracy`, `+200..+799` `mistake`/`miss`, `< +200` `blunder`/`miss`).
  4. **CP → Mate (Verteidiger lässt Matt zu):** Aus nicht-hoffnungsloser Stellung (`> -600 cp`) immer mindestens `mistake`/`blunder` (auch wenn Sigmoid-Verlust wegen tiefer Ausgangslage klein wirkt!).

### 3.4 Gleichwertige Züge, `forced`, `book`, `great`, `brilliant`, `miss`
- **Gleichwertige Züge (Multi-Best):** Weicht `played_move` vom `best_move` ab, liegt aber mit `clamped_expected_score_loss <= 0.005` (0.5 Prozentpunkte) bzw. `<= 10 cp` innerhalb der Gleichwertigkeitszone, wird er als `best` bzw. `excellent` gewertet; `great` ist ausgeschlossen.
- **`forced`:** Exakt `legal_moves_count == 1` (direkt aus `moves` ohne Engine-Aufwand). Keine sinnvolle Entscheidung → als `forced` klassifiziert und aus der Spiel-Accuracy ausgeschlossen (im Benchmark-Vergleich konfigurierbar).
- **`book` (mit Book-Blunder-Gate):** 4-Feld-EPD nach dem Zug liegt im CC0-Eröffnungsbuch (`lichess-org/chess-openings`) **und** das Spiel war bis dahin durchgehend im Buch **und** `clamped_expected_score_loss < 0.05` (kein Eröffnungs-Blunder oder zugelassenes Matt wird als `book` versteckt!).
- **`great` (einziger guter Zug):** `best`/`excellent`, nicht `forced`, keine triviale Rücknahme auf demselben Feld, MultiPV-2-Abstand zum zweitbesten Zug `>= 10–15` Prozentpunkte (bzw. einziger Matt-Zug), Ausgangsstellung noch nicht trivial entschieden (`alt_expected < 0.97`).
- **`brilliant` (fundiertes Figurenopfer):** `best`/`excellent`, echtes Figuren- oder Qualitätsopfer (`>= 2` Bauernwert, keine reinen Bauernopfer und keine normalen Abtausche — verifiziert über fesselungsbewusste SEE **und** mehrzügige Lasting-Offer-Prüfung, damit sofortige Gegenschläge ausgeschlossen werden), freiwilliges Opfer (sichere Alternative existierte), nach dem Zug nicht verloren (`expected_after >= 0.45`), vor dem Zug nicht bereits trivial ohne Opfer gewonnen (`expected_before < 0.97` bzw. MultiPV=2-Nachweis bei Mattopfern).
- **`miss` (verpasste Chance):** Der Gegner beging im vorherigen Halbzug einen Fehler (`prev_loss >= 10 %`), der Spieler hatte eine klare Gewinn-/Bestrafungschance und vergibt diese signifikant (`loss >= 10 %`), ohne aber in eine klar verlorene Stellung abzustürzen (sonst bleibt es `blunder`, damit `miss` niemals normale Blunder überschattet!).

### 3.5 Weiss-/Schwarz-Perspektive
- Layer 1 speichert konsequent **Weiss-POV** (`score_cp`, `score_mate`, `wdl_win/draw/loss` immer aus Sicht von Weiss, basierend auf dem tatsächlichen `side_to_move` der Stellung — **niemals** über `ply % 2`!).
- Layer 2 rechnet für Verlust- und Klassifizierungsberechnungen deterministisch in **Zugspieler-POV** um (`mover_eval = +white_eval` bei Weiss, `-white_eval` bei Schwarz; `mover_E = white_E` bei Weiss, `1 - white_E` bei Schwarz).
- UI-Darstellung (Eval-Bar, Graph, Erklärungstext) zeigt einheitlich Weiss-POV (mit klarer Vorzeichen-Konvention).
