# ChessLab – Datenmodell (SQLite WAL)

Dieses Dokument definiert das relationale Zielschema für **SQLite im WAL-Modus** (verwaltet über SQLAlchemy + Alembic). Es erzwingt die strikte Trennung von **unveränderten Rohdaten**, **Layer-1-Engine-Ergebnissen**, **versionierten Layer-2-Klassifizierungen**, **Layer-3-Coaching-/Trainingsdaten** sowie **Betriebs- und Cache-Tabellen**.

---

## 1. Kernprinzipien des Datenmodells

1. **Unveränderliche Rohdaten:** `games.raw_json` und `games.raw_pgn` werden exakt wie von Chess.com empfangen gespeichert und niemals überschrieben.
2. **Vollständige Herkunftsdokumentation:** Abgeleitete Felder tragen explizite Provenienz-Spalten (`identity_source`, `start_time_source`, `clock_semantics`, `ineligible_reason`, `parse_status`).
3. **Wiederverwendbarkeit von Layer 1:** `evaluations` gehören zu einem `analysis_run` (mit vollständigem Engine-/NNUE-/Such-Fingerprint). `classifications` referenzieren einen `analysis_run` unter einer `model_version` — neue Bewertungsmodelle erfordern **keinen** neuen Stockfish-Lauf.
4. **Unverfälschte Roh-Deltas:** `classifications` speichern sowohl die unveränderten vorzeichenbehafteten Differenzen (`raw_cp_delta`, `raw_win_pct_delta`, `raw_expected_score_delta`) als auch die transparent gekappten Verlustwerte (`clamped_expected_loss`) und ein `is_negative_loss`-Flag.
5. **Wiederholungsbewusstes Caching:** `position_cache` schlüsselt nicht nur nach statischer FEN, sondern über `position_history_hash` (inkl. Stellungswiederholungen seit letztem unumkehrbaren Zug) + `halfmove_clock` + Engine-/NNUE-SHA-256 + Suchparameter.

---

## 2. Entity-Relationship-Übersicht

```mermaid
erDiagram
    players ||--o{ rating_snapshots : "has"
    players ||--o{ games : "plays_as_white_or_black"
    games ||--o{ moves : "contains"
    games ||--o{ analysis_runs : "analyzed_by"
    analysis_runs ||--o{ evaluations : "produces"
    analysis_runs ||--o{ classifications : "scored_by_model"
    moves ||--o{ evaluations : "evaluated_at"
    moves ||--o{ classifications : "classified_at"
    classifications ||--o{ tactical_errors : "explains"
    games ||--o{ training_puzzles : "generates"
    moves ||--o{ training_puzzles : "originates_from"
    training_puzzles ||--o{ training_attempts : "practiced_in"
    players ||--o{ sync_state : "tracks"
```

---

## 3. Tabellenspezifikation (12 Kernentitäten + `position_cache`)

### 3.1 Rohdaten & Spieler

#### `players`
Repräsentiert den Hauptspieler (`sajanthinio`) sowie importierte Gegner mit stabiler Fallback-Identität (resistent gegen Umbenennung/Löschung wie `x-<id>`).

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `source` | `TEXT` | `NOT NULL DEFAULT 'chesscom'` |
| `player_key` | `TEXT` | `NOT NULL UNIQUE` — `chesscom:uuid:{uuid}` (primär) oder `chesscom:username:{lower}` (Fallback) |
| `identity_source` | `TEXT` | `NOT NULL` (`'uuid'` \| `'username'`) |
| `external_uuid` | `TEXT` | `NULL` (Chess.com Player-UUID, wenn bekannt) |
| `external_player_id` | `INTEGER` | `NULL` (Chess.com numerische `player_id`, z. B. `242149711`) |
| `username_current` | `TEXT` | `NOT NULL` (letzter bekannter Original-Case-Username) |
| `username_lower` | `TEXT` | `NOT NULL` (indiziert für schnelle Suche) |
| `profile_url` | `TEXT` | `NULL` |
| `country_code` | `TEXT` | `NULL` (z. B. `'CH'`) |
| `joined_at_utc` | `TEXT` | `NULL` (ISO-8601 UTC) |
| `is_primary_user` | `INTEGER` | `NOT NULL DEFAULT 0` (`1` für `sajanthinio`) |
| `raw_profile_json` | `TEXT` | `NULL` (unverändertes `/player/{user}`-JSON) |
| `created_at_utc` | `TEXT` | `NOT NULL` |
| `updated_at_utc` | `TEXT` | `NOT NULL` |

#### `rating_snapshots`
Historische Rating- und Statistik-Schnappschüsse aus `/player/{user}/stats` (ergänzt spielbezogene Ratings in `games`).

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `player_id` | `INTEGER` | `NOT NULL REFERENCES players(id)` |
| `captured_at_utc` | `TEXT` | `NOT NULL` |
| `time_class` | `TEXT` | `NOT NULL` (`'bullet'` \| `'blitz'` \| `'rapid'` \| `'daily'`) |
| `rating` | `INTEGER` | `NOT NULL` |
| `rd` | `INTEGER` | `NULL` (Glicko Rating Deviation) |
| `best_rating` | `INTEGER` | `NULL` |
| `wins` | `INTEGER` | `NULL` |
| `losses` | `INTEGER` | `NULL` |
| `draws` | `INTEGER` | `NULL` |
| `raw_stats_json` | `TEXT` | `NOT NULL` |

#### `games`
Kanonische Partie-Entität. Speichert Rohdaten unverändert und trennt Importfähigkeit von V1-Analysefähigkeit.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `source` | `TEXT` | `NOT NULL DEFAULT 'chesscom'` |
| `source_game_key` | `TEXT` | `NOT NULL UNIQUE` — `chesscom:uuid:{uuid}` → Fallback `chesscom:url:{url}` → `chesscom:hash:{sha256}` |
| `identity_source` | `TEXT` | `NOT NULL` (`'uuid'` \| `'url'` \| `'pgn_hash'`) |
| `external_uuid` | `TEXT` | `NULL` (indiziert) |
| `external_url` | `TEXT` | `NULL` (indiziert) |
| `archive_month` | `TEXT` | `NULL` (`'YYYY/MM'`) |
| `white_player_id` | `INTEGER` | `NOT NULL REFERENCES players(id)` |
| `black_player_id` | `INTEGER` | `NOT NULL REFERENCES players(id)` |
| `white_username_at_game` | `TEXT` | `NOT NULL` (historischer Name zum Zeitpunkt der Partie) |
| `black_username_at_game` | `TEXT` | `NOT NULL` |
| `white_rating` | `INTEGER` | `NULL` |
| `black_rating` | `INTEGER` | `NULL` |
| `white_result_raw` | `TEXT` | `NOT NULL` (z. B. `'win'`, `'checkmated'`, oder unbekannter Code) |
| `black_result_raw` | `TEXT` | `NOT NULL` |
| `result_pgn` | `TEXT` | `NULL` (`'1-0'` \| `'0-1'` \| `'1/2-1/2'` \| `'*'`) |
| `termination_normalized` | `TEXT` | `NOT NULL` (`'checkmate'` \| `'resignation'` \| `'timeout'` \| `'abandoned'` \| `'stalemate'` \| `'repetition'` \| `'insufficient'` \| `'timevsinsufficient'` \| `'agreed'` \| `'50move'` \| `'unknown'`) |
| `termination_raw_pgn` | `TEXT` | `NULL` (roher `[Termination]`-String, niemals für Sieger-Parsing!) |
| `rules` | `TEXT` | `NOT NULL` (`'chess'`, `'chess960'`, ...) |
| `time_class` | `TEXT` | `NOT NULL` (`'bullet'` \| `'blitz'` \| `'rapid'` \| `'daily'` \| `'other'`) |
| `time_control_raw` | `TEXT` | `NOT NULL` (z. B. `'180'`, `'20+1'`, `'1/604800'`) |
| `base_time_seconds` | `INTEGER` | `NULL` (abgeleitet für Live-Partien) |
| `increment_seconds` | `INTEGER` | `NULL` (abgeleitet für Live-Partien) |
| `rated` | `INTEGER` | `NOT NULL` (`0` / `1`) |
| `started_at_utc` | `TEXT` | `NULL` (ISO-8601 UTC) |
| `start_time_source` | `TEXT` | `NOT NULL` (`'json_start_time'` \| `'pgn_utc_header'` \| `'missing'`) |
| `ended_at_utc` | `TEXT` | `NULL` (ISO-8601 UTC aus `end_time`) |
| `eco_code` | `TEXT` | `NULL` (z. B. `'C50'`, aus PGN `[ECO]`) |
| `eco_url` | `TEXT` | `NULL` (aus JSON `eco`; kann fehlen oder `/Undefined` sein) |
| `initial_setup_fen` | `TEXT` | `NOT NULL` (aus JSON `initial_setup` / Standard-Start-FEN) |
| `final_fen_raw` | `TEXT` | `NULL` (historisches JSON `fen` unverändert, 4- oder 6-Feld) |
| `final_fen_reconstructed` | `TEXT` | `NULL` (6-Feld-FEN aus PGN-Rekonstruktion) |
| `ply_count` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `clock_semantics` | `TEXT` | `NOT NULL` (`'remaining_live'` \| `'elapsed_daily'` \| `'none'`) |
| `chesscom_accuracy_white` | `REAL` | `NULL` (nur Vergleichsreferenz, optional) |
| `chesscom_accuracy_black` | `REAL` | `NULL` |
| `parse_status` | `TEXT` | `NOT NULL` (`'ok'` \| `'partial'` \| `'failed'`) |
| `parse_error` | `TEXT` | `NULL` |
| `analysis_eligible` | `INTEGER` | `NOT NULL` (`1` nur wenn `parse_status='ok'`, `rules='chess'`, `time_class IN ('bullet','blitz','rapid')`, `ply_count >= 1`) |
| `ineligible_reason` | `TEXT` | `NULL` (z. B. `'daily_mode_out_of_v1_scope'`, `'non_standard_rules:chess960'`, `'pgn_parse_failed'`) |
| `raw_json` | `TEXT` | `NOT NULL` (unverändertes JSON-Objekt aus Chess.com-Archiv) |
| `raw_pgn` | `TEXT` | `NULL` (unveränderter PGN-Text) |
| `raw_pgn_sha256` | `TEXT` | `NULL` |
| `imported_at_utc` | `TEXT` | `NOT NULL` |

#### `moves`
Aus PGN und vollständiger Zughistorie rekonstruierte Halbzüge einer Partie.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `game_id` | `INTEGER` | `NOT NULL REFERENCES games(id) ON DELETE CASCADE` |
| `ply` | `INTEGER` | `NOT NULL` (1-basiert: `1..ply_count`) |
| `fullmove_number` | `INTEGER` | `NOT NULL` |
| `side_to_move` | `TEXT` | `NOT NULL` (`'white'` \| `'black'`) |
| `san` | `TEXT` | `NOT NULL` |
| `uci` | `TEXT` | `NOT NULL` |
| `fen_before` | `TEXT` | `NOT NULL` (vollständige 6-Feld-FEN aus Rekonstruktion) |
| `fen_after` | `TEXT` | `NOT NULL` (vollständige 6-Feld-FEN aus Rekonstruktion) |
| `epd_before` | `TEXT` | `NOT NULL` (4-Feld-EPD für Eröffnungsbuch & Benchmark-Overlap-Check) |
| `position_history_hash` | `TEXT` | `NOT NULL` (Hash aus `epd_before` + Wiederholungszähler seit letztem unumkehrbaren Zug) |
| `halfmove_clock_before` | `INTEGER` | `NOT NULL` |
| `legal_moves_count` | `INTEGER` | `NOT NULL` (erlaubt direkte `forced`-Erkennung ohne Engine) |
| `is_capture` | `INTEGER` | `NOT NULL` |
| `is_check` | `INTEGER` | `NOT NULL` |
| `is_checkmate` | `INTEGER` | `NOT NULL` |
| `clock_raw` | `TEXT` | `NULL` (roher `[%clk ...]`-Inhalt) |
| `clock_remaining_ms` | `INTEGER` | `NULL` (nur für Live-Partien; `NULL` bei Daily!) |
| `time_spent_ms` | `INTEGER` | `NULL` (abgeleitet bei Live unter Berücksichtigung von Post-Increment; direkt bei Daily) |
| `raw_clock_delta_ms` | `INTEGER` | `NULL` (ungekappte Uhrzeitdifferenz zur Diagnose) |
| — | `UNIQUE` | `(game_id, ply)` |

---

### 3.2 Layer 1: Engine Evaluation & Reproduzierbarkeit

#### `analysis_runs`
Metadaten eines vollständigen oder abgebrochenen Engine-Laufs für eine Partie.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `game_id` | `INTEGER` | `NOT NULL REFERENCES games(id) ON DELETE CASCADE` |
| `status` | `TEXT` | `NOT NULL` (`'running'` \| `'completed'` \| `'partial'` \| `'failed'` \| `'superseded'`) |
| `search_profile` | `TEXT` | `NOT NULL` (`'quick'` \| `'standard'` \| `'deep'` \| `'validation'`) |
| `paired_root_enabled` | `INTEGER` | `NOT NULL DEFAULT 1` |
| `cold_tt` | `INTEGER` | `NOT NULL DEFAULT 1` |
| `node_budget` | `INTEGER` | `NOT NULL` |
| `depth_limit` | `INTEGER` | `NULL` |
| `movetime_cap_ms` | `INTEGER` | `NOT NULL` |
| `multipv_default` | `INTEGER` | `NOT NULL DEFAULT 1` |
| `engine_name` | `TEXT` | `NOT NULL` |
| `engine_version` | `TEXT` | `NOT NULL` |
| `engine_binary_sha256` | `TEXT` | `NOT NULL` |
| `nnue_file` | `TEXT` | `NULL` |
| `nnue_sha256` | `TEXT` | `NULL` |
| `platform_arch` | `TEXT` | `NOT NULL` (z. B. `'Darwin-arm64-AppleM5'` / Proxmox-ISA) |
| `threads` | `INTEGER` | `NOT NULL DEFAULT 1` |
| `hash_mb` | `INTEGER` | `NOT NULL` |
| `syzygy_enabled` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `syzygy_signature` | `TEXT` | `NULL` |
| `config_json` | `TEXT` | `NOT NULL` (vollständige serialisierte Laufkonfiguration) |
| `total_time_ms` | `INTEGER` | `NULL` |
| `time_capped_positions_count` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `error_message` | `TEXT` | `NULL` |
| `started_at_utc` | `TEXT` | `NOT NULL` |
| `finished_at_utc` | `TEXT` | `NULL` |

#### `evaluations`
Unveränderte Stockfish-Rohausgaben je Halbzug, Scope (`root_best`, `root_played_searchmoves`, `post_move`, `mate_hunt`) und MultiPV-Rang.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `analysis_run_id` | `INTEGER` | `NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE` |
| `move_id` | `INTEGER` | `NULL REFERENCES moves(id) ON DELETE CASCADE` (`NULL` nur für optionale Ply-0-Startstellung, falls separat gespeichert) |
| `ply` | `INTEGER` | `NOT NULL` (`0..ply_count`) |
| `eval_scope` | `TEXT` | `NOT NULL` (`'root_best'` \| `'root_played_searchmoves'` \| `'post_move'` \| `'mate_hunt'`) |
| `multipv_rank` | `INTEGER` | `NOT NULL DEFAULT 1` |
| `restricted_move_uci` | `TEXT` | `NULL` (gesetzt bei `searchmoves <played>`) |
| `pov_side` | `TEXT` | `NOT NULL DEFAULT 'white'` (normiert auf Weiss-POV, abgeleitet aus Side-to-Move) |
| `score_cp` | `INTEGER` | `NULL` (Weiss-POV Centipawns; `NULL` bei Matt) |
| `score_mate` | `INTEGER` | `NULL` (Weiss-POV Züge bis Matt, `+` = Weiss setzt matt, `-` = Schwarz setzt matt; niemals mehrdeutiges `0`) |
| `is_terminal` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `terminal_type` | `TEXT` | `NULL` (`'checkmate_white_wins'` \| `'checkmate_black_wins'` \| `'stalemate'` \| `'draw_insufficient'` \| `'draw_repetition'` \| `'draw_50move'`) |
| `wdl_win` | `INTEGER` | `NULL` (Weiss-POV per mille `0..1000` aus `UCI_ShowWDL`) |
| `wdl_draw` | `INTEGER` | `NULL` |
| `wdl_loss` | `INTEGER` | `NULL` |
| `best_move_uci` | `TEXT` | `NULL` |
| `pv_uci` | `TEXT` | `NULL` (Leerzeichen-getrennte UCI-Variante) |
| `nodes_budget` | `INTEGER` | `NOT NULL` |
| `nodes_searched` | `INTEGER` | `NOT NULL` |
| `depth_reached` | `INTEGER` | `NOT NULL` |
| `seldepth` | `INTEGER` | `NULL` |
| `time_ms` | `INTEGER` | `NOT NULL` |
| `tbhits` | `INTEGER` | `NULL` |
| `hashfull` | `INTEGER` | `NULL` |
| `cold_tt` | `INTEGER` | `NOT NULL` |
| `stop_reason` | `TEXT` | `NOT NULL` (`'nodes_limit'` \| `'depth_limit'` \| `'movetime_cap'` \| `'mate_found'` \| `'terminal'` \| `'cache_hit'` \| `'error'`) |
| `is_time_capped` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `cache_hit` | `INTEGER` | `NOT NULL DEFAULT 0` |
| — | `UNIQUE` | `(analysis_run_id, ply, eval_scope, multipv_rank)` |

#### `position_cache` *(Zusatzentität für sicheres, wiederholungsbewusstes Caching)*

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `cache_key` | `TEXT` | `PRIMARY KEY` (`sha256` über `position_history_hash`, `halfmove_clock`, `engine_binary_sha256`, `nnue_sha256`, `search_profile`, `node_budget`, `movetime_cap_ms`, `multipv`, `cold_tt`, `syzygy_signature`, `restricted_move_uci`) |
| `position_history_hash` | `TEXT` | `NOT NULL` |
| `epd` | `TEXT` | `NOT NULL` |
| `halfmove_clock` | `INTEGER` | `NOT NULL` |
| `engine_binary_sha256` | `TEXT` | `NOT NULL` (indiziert für schnelle Invalidierung alter Engine-Versionen) |
| `nnue_sha256` | `TEXT` | `NULL` |
| `search_profile` | `TEXT` | `NOT NULL` |
| `payload_json` | `TEXT` | `NOT NULL` (serialisierte exakte MultiPV-Ergebnisse, niemals time-capped oder fehlerhafte Suchen) |
| `created_at_utc` | `TEXT` | `NOT NULL` |
| `last_hit_at_utc` | `TEXT` | `NOT NULL` |
| `hit_count` | `INTEGER` | `NOT NULL DEFAULT 0` |

---

### 3.3 Layer 2: Move Quality (Versionierte Klassifizierungen)

#### `classifications`
Versionierte Bewertungsableitung auf Basis eines `analysis_run`. Speichert Rohwerte **und** gekappte Werte nebeneinander.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `analysis_run_id` | `INTEGER` | `NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE` |
| `move_id` | `INTEGER` | `NOT NULL REFERENCES moves(id) ON DELETE CASCADE` |
| `model_version` | `TEXT` | `NOT NULL` (z. B. `'model_a_cpl_v1'`, `'model_b_lichess_v1'`, `'model_c_winpct_v1'`, `'model_e_calibrated_v1'`) |
| `eval_before_cp_mover` | `INTEGER` | `NULL` (Zugspieler-POV) |
| `eval_after_cp_mover` | `INTEGER` | `NULL` (Zugspieler-POV aus gepaarter Root- oder Post-Move-Suche) |
| `expected_score_before` | `REAL` | `NULL` (`[0.0, 1.0]` — Zugspieler-POV) |
| `expected_score_after` | `REAL` | `NULL` (`[0.0, 1.0]`) |
| `expected_score_source` | `TEXT` | `NOT NULL` (`'lichess_logistic'` \| `'stockfish_wdl'` \| `'calibrated_v1'`) |
| `raw_cp_loss` | `INTEGER` | `NULL` (**ungekappt**, kann negativ sein!) |
| `clamped_cp_loss` | `INTEGER` | `NULL` (`max(0, raw_cp_loss)`) |
| `raw_expected_score_loss` | `REAL` | `NULL` (**ungekappt**, kann negativ sein!) |
| `clamped_expected_score_loss` | `REAL` | `NULL` (`max(0.0, raw_expected_score_loss)`) |
| `is_negative_loss` | `INTEGER` | `NOT NULL DEFAULT 0` (`1` wenn `raw_expected_score_loss < 0` oder `raw_cp_loss < 0`) |
| `classification` | `TEXT` | `NOT NULL` (`'best'` \| `'excellent'` \| `'good'` \| `'inaccuracy'` \| `'mistake'` \| `'blunder'` \| `'brilliant'` \| `'great'` \| `'book'` \| `'miss'` \| `'forced'` \| `'uncertain'`) |
| `move_accuracy` | `REAL` | `NULL` (`[0.0, 100.0]`) |
| `is_book` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `is_forced` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `is_uncertain` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `uncertainty_reason` | `TEXT` | `NULL` (z. B. `'time_capped'`, `'depth_instability'`, `'negative_loss_spike'`) |
| `second_best_gap_expected` | `REAL` | `NULL` (aus MultiPV=2, falls berechnet) |
| `game_phase` | `TEXT` | `NOT NULL` (`'opening'` \| `'middlegame'` \| `'endgame'`) |
| `decision_trace_json` | `TEXT` | `NULL` (transparente Regel-Flags für Debugging & Benchmarks) |
| `created_at_utc` | `TEXT` | `NOT NULL` |
| — | `UNIQUE` | `(analysis_run_id, move_id, model_version)` |

---

### 3.4 Layer 3: Coaching & Persönliches Training

#### `tactical_errors`
Board-verifizierte Fehlerursachen mit Pflicht-Nachweisvariante.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `classification_id` | `INTEGER` | `NOT NULL REFERENCES classifications(id) ON DELETE CASCADE` |
| `game_id` | `INTEGER` | `NOT NULL REFERENCES games(id) ON DELETE CASCADE` |
| `move_id` | `INTEGER` | `NOT NULL REFERENCES moves(id) ON DELETE CASCADE` |
| `detector_version` | `TEXT` | `NOT NULL` |
| `error_type` | `TEXT` | `NOT NULL` (`'hanging_piece'` \| `'knight_fork'` \| `'fork'` \| `'pin'` \| `'skewer'` \| `'double_attack'` \| `'discovered_attack'` \| `'missed_mate'` \| `'allowed_mate'` \| `'back_rank'` \| `'overlooked_threat'` \| `'time_trouble'` \| `'impulsive_error'` \| `'delayed_material_loss'`) |
| `severity_expected_loss` | `REAL` | `NOT NULL` |
| `target_square` | `TEXT` | `NULL` |
| `proof_pv_uci` | `TEXT` | `NOT NULL` (durch `chess.Board` verifizierte, 100 % legale Beweisvariante) |
| `proof_pv_san` | `TEXT` | `NOT NULL` |
| `evidence_json` | `TEXT` | `NOT NULL` (strukturierte Board-Fakten: SEE-Gewinn, Figuren, Felder) |
| `explanation_text` | `TEXT` | `NOT NULL` (deterministisch aus `evidence_json` generiert) |
| `created_at_utc` | `TEXT` | `NOT NULL` |

#### `training_puzzles`
Aus persönlichen Fehlern und verpassten Chancen generierte, über 4-Feld-EPD deduplizierte Aufgaben.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `player_id` | `INTEGER` | `NOT NULL REFERENCES players(id)` |
| `source_game_id` | `INTEGER` | `NOT NULL REFERENCES games(id)` |
| `source_move_id` | `INTEGER` | `NOT NULL REFERENCES moves(id)` |
| `epd_key` | `TEXT` | `NOT NULL` (4-Feld-EPD zur Deduplizierung) |
| `fen` | `TEXT` | `NOT NULL` |
| `side_to_move` | `TEXT` | `NOT NULL` |
| `puzzle_kind` | `TEXT` | `NOT NULL` (`'avoid_blunder'` \| `'punish_opponent'` \| `'find_mate'`) |
| `primary_error_type` | `TEXT` | `NULL` |
| `solution_pv_uci` | `TEXT` | `NOT NULL` (mehrzügige Forcierungslinie) |
| `expected_loss_origin` | `REAL` | `NOT NULL` |
| `srs_box` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `due_at_utc` | `TEXT` | `NOT NULL` |
| `status` | `TEXT` | `NOT NULL DEFAULT 'active'` (`'active'` \| `'mastered'` \| `'archived'`) |
| `created_at_utc` | `TEXT` | `NOT NULL` |
| — | `UNIQUE` | `(player_id, epd_key)` |

#### `training_attempts`
Protokoll jedes Trainingsversuchs zur Messung der tatsächlichen Trainingswirksamkeit.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `puzzle_id` | `INTEGER` | `NOT NULL REFERENCES training_puzzles(id) ON DELETE CASCADE` |
| `attempted_at_utc` | `TEXT` | `NOT NULL` |
| `played_moves_uci` | `TEXT` | `NOT NULL` |
| `is_correct` | `INTEGER` | `NOT NULL` (`0` / `1`, inkl. Anerkennung gleichwertiger Engine-Alternativen) |
| `hints_used` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `response_time_ms` | `INTEGER` | `NULL` |
| `srs_box_before` | `INTEGER` | `NOT NULL` |
| `srs_box_after` | `INTEGER` | `NOT NULL` |

---

### 3.5 Betrieb: Persistente Job Queue & Sync-Status

#### `jobs`
Persistente, absturzsichere Job Queue in SQLite (ersetzt Redis/Celery).

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `job_type` | `TEXT` | `NOT NULL` (`'sync_chesscom'` \| `'analyze_game'` \| `'classify_run'` \| `'detect_tactics'` \| `'build_puzzles'` \| `'maintenance'`) |
| `idempotency_key` | `TEXT` | `NOT NULL` (partiell `UNIQUE` über `WHERE status IN ('queued', 'running')`) |
| `priority` | `INTEGER` | `NOT NULL DEFAULT 100` (niedriger = höhere Priorität) |
| `status` | `TEXT` | `NOT NULL` (`'queued'` \| `'running'` \| `'completed'` \| `'failed'` \| `'cancelled'`) |
| `payload_json` | `TEXT` | `NOT NULL` |
| `attempt_count` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `max_attempts` | `INTEGER` | `NOT NULL DEFAULT 3` |
| `run_after_utc` | `TEXT` | `NOT NULL` (für Retry-Backoff) |
| `worker_id` | `TEXT` | `NULL` |
| `locked_at_utc` | `TEXT` | `NULL` |
| `lease_expires_at_utc` | `TEXT` | `NULL` (Heartbeat-Ablauf für Crash-Recovery) |
| `progress_done` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `progress_total` | `INTEGER` | `NOT NULL DEFAULT 0` |
| `last_error` | `TEXT` | `NULL` |
| `created_at_utc` | `TEXT` | `NOT NULL` |
| `updated_at_utc` | `TEXT` | `NOT NULL` |
| `finished_at_utc` | `TEXT` | `NULL` |

#### `sync_state`
Persistenter Synchronisationsstatus pro Chess.com-Endpunkt/Monatsarchiv inkl. `ETag` für `304 Not Modified`.

| Spalte | Typ | Constraints / Beschreibung |
|---|---|---|
| `id` | `INTEGER` | `PRIMARY KEY AUTOINCREMENT` |
| `player_id` | `INTEGER` | `NOT NULL REFERENCES players(id)` |
| `resource_type` | `TEXT` | `NOT NULL` (`'profile'` \| `'stats'` \| `'archives_index'` \| `'monthly_games'`) |
| `resource_key` | `TEXT` | `NOT NULL` (z. B. `'2026/12'` oder `'index'`) |
| `endpoint_url` | `TEXT` | `NOT NULL` |
| `etag` | `TEXT` | `NULL` (Weak ETag `W/"..."` für `If-None-Match`) |
| `last_modified_raw` | `TEXT` | `NULL` (nur informativ; nicht für `If-Modified-Since`) |
| `last_http_status` | `INTEGER` | `NULL` (`200`, `304`, `429`, ...) |
| `games_count_last_seen` | `INTEGER` | `NULL` (`0` bei leerem Archiv wie `2026/06`) |
| `is_finalized_month` | `INTEGER` | `NOT NULL DEFAULT 0` (`1` für abgeschlossene Vergangenheitsmonate) |
| `last_synced_at_utc` | `TEXT` | `NULL` |
| `last_error` | `TEXT` | `NULL` |
| — | `UNIQUE` | `(player_id, resource_type, resource_key)` |

---

## 4. Indizes & SQLite-WAL-Betriebsparameter

- **Kern-Indizes (Alembic-Initialmigration `0001_phase1`):**
  - `players(external_uuid)`, `players(username_lower)`
  - `rating_snapshots(player_id, time_class, captured_at_utc)`
  - `games(external_uuid)`, `games(external_url)`, `games(archive_month)`
  - `games(time_class, rules, analysis_eligible, ended_at_utc)`
  - `games(white_player_id, ended_at_utc)` & `games(black_player_id, ended_at_utc)`
  - `moves(epd_before)` (für Benchmark-Overlap- & Eröffnungsabfragen)
  - `import_runs(username)`
- **Verbindungs-PRAGMAs:** `journal_mode = WAL`, `synchronous = NORMAL`, `foreign_keys = ON`, `busy_timeout = 5000`, `temp_store = MEMORY`; schreibende Transaktionen explizit via `BEGIN IMMEDIATE`.

---

## 5. Umsetzungsstand & dokumentierte Schema-Abweichungen in Phase 1 (`0001_phase1`)

In Phase 1 (`backend/chesslab/db/migrations/versions/0001_phase1_data_acquisition.py`) wurden ausschliesslich die für Data Acquisition benötigten Tabellen umgesetzt. Abweichungen und gezielte Ergänzungen gegenüber dem Phase-0-Entwurf:

1. **Zurückgestellte Tabellen (ab Phase 2–7):** `analysis_runs`, `evaluations`, `position_cache`, `classifications`, `tactical_errors`, `training_puzzles`, `training_attempts` und `jobs` werden gezielt in den zugehörigen Folgephasen per Alembic-Folgemigrationen angelegt.
2. **Zusätzliche Betriebs-/Audit-Tabellen in Phase 1:**
   - `import_runs`: Persistente Protokollierung jedes Voll- oder Inkremental-Imports (Status `running`/`completed`/`failed`/`interrupted`, Archiv-, Spiel-, Zug-, Konflikt- und Fehlerzähler).
   - `identity_conflicts`: Explizites Audit-Log für widersprüchliche UUID-/URL-/Fallback-Identitäten (verhindert stillschweigendes Zusammenführen).
3. **Gezielte Datenqualitäts-Spalten ergänzt:**
   - `games`: `termination_username_mismatch`, `pgn_timezone_raw`, `tournament_url`, `match_url`, `raw_fen_field_count`, `final_fen_epd_matches`, `accuracies_updated_at_utc`, `data_quality_flags_json`, `raw_json_sha256`, `metadata_updated_at_utc`; `identity_source` nutzt `composite_fallback` (statt bare `pgn_hash`), da ein PGN-Hash allein keine global sichere Identität darstellt.
   - `moves`: `is_castling`, `is_en_passant`, `promotion_piece` und `data_quality_status` (`ok` | `post_increment` | `daily_elapsed` | `missing_clock` | `invalid_clock` | `anomalous_clock` | `no_time_control`).
   - `sync_state`: `is_finalized_month` wurde durch `import_complete` und `last_revalidated_at_utc` ersetzt, da historische Monatsarchive nicht als unveränderlich behandelt werden, sondern konservativ per ETag revalidiert und auf lokale Vollständigkeit geprüft werden.

---

## 6. Umsetzungsstand Phase 2 (`0002_phase2`)

In Phase 2 (`backend/chesslab/db/migrations/versions/0002_phase2_analysis_core.py`) wurden die Analyse-Core-Tabellen ergänzt (ohne die bestehende Phase-1-Datenbank zu verändern):

- **`engine_fingerprints`** *(neu normalisiert gegenüber Phase-0-Entwurf)*: Speichert `fingerprint_key`, `engine_name`, `engine_version`, `binary_path`, `binary_sha256`, `nnue_file`, `nnue_embedded`, `nnue_sha256`, `platform_arch`, `compiler_info` und `supported_options_json` zentral.
- **`analysis_runs`**: Versionierte Analyseläufe mit `is_preferred`-Auswahlflag (ältere Läufe bleiben unverändert erhalten), Suchprofil, Reset-Strategie, Fortschritt, Eskalations-, Cache-Hit- und Time-Cap-Zählern.
- **`evaluations`**: Strikte Trennung von `root_free`, `root_played_restricted`, `adaptive_root_free`, `adaptive_root_played` und `terminal`; getrennte Roh-/Weiss-/Mover-Scores für CP vs. Mate (keine künstliche Mate→CP-Konvertierung), Engine-WDL, Bound-Flags, `claimable_draw_flags`, PV-Legalität (`pv_is_legal`), ehrliche `stop_reason_reliability`, unveränderte negative Paired-Root-Deltas und `contradiction_detected`.
- **`position_cache`**: Zusammengesetzter SHA-256-Key über Stellung, Zughistorie, Halbzugzähler, Engine-/NNUE-Hash, Threads/Hash/WDL, Node-Budget, MultiPV, `restricted_move_uci`, Reset-Strategie und Syzygy; speichert ausschliesslich vollständige, nicht-zeitlimitierte, nicht-geboundete, legale Ergebnisse.
- **`jobs`**: Persistente SQLite-Queue mit Priorität, partiellem Unique-Index `ux_jobs_active_idempotency`, Leases, Heartbeats, Retry-Limits und `analysis_run_id`-Verknüpfung für Wiederaufnahme.
- **Noch zurückgestellt (Phase 3–7):** `classifications`, `tactical_errors`, `training_puzzles`, `training_attempts`.
