# ChessLab – API-Vertrag (Chess.com PubAPI & Interne Schnittstellen)

Dieses Dokument speichert den empirisch verifizierten Vertrag mit der **offiziellen Chess.com Published-Data API** sowie die geplante interne REST-Schnittstellengrenze von ChessLab.

Alle Chess.com-Zahlen und HTTP-Header-Fakten wurden am **`2026-12-09T13:42:02Z`** reproduzierbar über **[research/scripts/verify_chesscom_api.py](../research/scripts/verify_chesscom_api.py)** für den Account **`sajanthinio`** über **alle 29 verfügbaren Monatsarchive (`2023/02` bis `2026/12`, insgesamt `1'123` Partien)** gemessen.

---

## 1. Chess.com Published-Data API – Verifizierte Endpunkte & HTTP-Verhalten

**Basis-URL:** `https://api.chess.com/pub`  
**Verbot:** Es werden **keine** undokumentierten privaten Endpunkte (z. B. `/callback/...`) verwendet.  
**Offizielle Quelle:** `https://www.chess.com/news/view/published-data-api` (zuletzt redaktionell geprüft `2022-05-10` — veraltete Teile sind unten explizit dokumentiert).

### 1.1 Empirisch getestete HTTP-Header & Conditional Requests (Live-Messung `2026-12-09`)

Getestet streng sequenziell (`0.2 s` Pause) mit `Accept-Encoding: gzip` und beschreibendem `User-Agent`:

| Endpunkt | HTTP Status | `ETag` (Weak) | `If-None-Match` → Status | `If-Modified-Since` → Status | `Cache-Control` | `Content-Encoding` (Ratio) | `Content-Type` | CDN (`server` / `cf-cache-status`) |
|---|---:|---|---:|---:|---|---|---|---|
| `/player/sajanthinio` | `200` | `W/"39f806..."` | **`304`** (`0 B`) | **`200`** (`299 B`) | `public, max-age=5` | `gzip` (`0.647`, 299/462 B) | `application/json; charset=utf-8` | `cloudflare` (`EXPIRED`→`HIT`) |
| `/player/sajanthinio/stats` | `200` | `W/"2a0ba1..."` | **`304`** (`0 B`) | **`200`** (`410 B`) | `public, max-age=5` | `gzip` (`0.410`, 410/1'001 B) | `application/json; charset=utf-8` | `cloudflare` (`REVALIDATED`→`HIT`) |
| `/player/sajanthinio/games/archives` | `200` | `W/"fd6916..."` | **`304`** (`0 B`) | **`200`** (`180 B`) | `public, max-age=60` | `gzip` (`0.101`, 180/1'783 B) | `application/json; charset=utf-8` | `cloudflare` (`REVALIDATED`→`HIT`) |
| `/player/sajanthinio/games/2023/02` | `200` | `W/"1d3b61..."` | **`304`** (`0 B`) | **`200`** (`58'239 B`) | `public, max-age=5` | `gzip` (`0.233`, 58.2/250.4 KB) | `application/json; charset=utf-8` | `cloudflare` (`REVALIDATED`→`HIT`) |
| `/player/sajanthinio/games/2026/12` | `200` | `W/"edf619..."` | **`304`** (`0 B`) | **`200`** (`101'975 B`) | `public, max-age=5` | `gzip` (`0.217`, 101.8/468.5 KB) | `application/json; charset=utf-8` | `cloudflare` (`REVALIDATED`→`HIT`) |
| `/player/sajanthinio/games/2026/12/pgn` | `200` | `W/"36863e..."` | **`304`** (`0 B`) | **`200`** (`333'606 B`) | `public, max-age=5` | **kein `gzip`** (`1.000`, 333.6 KB) | `application/vnd.chess-pgn; charset=utf-8; charset=utf-8` | `cloudflare` (`REVALIDATED`→`HIT`) |

#### Zentrale Erkenntnisse zum HTTP-Protokoll
1. **`ETag` / `If-None-Match` funktioniert zuverlässig (6/6 Endpunkte → HTTP `304`, `0` Wire-Bytes).** Der inkrementelle Sync **muss** `ETag` persistieren und per `If-None-Match` validieren.
2. **`If-Modified-Since` funktioniert aktuell NICHT (6/6 Endpunkte → HTTP `200` mit vollem Body)!** Ursache: Chess.com sendet ein nicht RFC-9110-konformes `Last-Modified`-Format (`Wednesday, 09-Dec-2026 11:26:15 GMT+0000` statt `Wed, 09 Dec 2026 11:26:15 GMT`). `Last-Modified` darf daher nur informativ geloggt, aber nicht als primärer Revalidierungsmechanismus genutzt werden.
3. **`gzip` spart 77–90 % Bandbreite auf JSON-Endpunkten**, während `/pgn` trotz `Accept-Encoding: gzip` und `Vary: accept-encoding` unkomprimiert ausgeliefert wird (und zudem einen doppelten `charset=utf-8`-Parameter sowie `application/vnd.chess-pgn` statt des dokumentierten `application/x-chess-pgn` sendet).
4. **JSON-LD `Link`-Header** sind auf Profile, Archives, Monthly Games und `/pgn` vorhanden (`rel="http://www.w3.org/ns/json-ld#context"`).
5. **Explizit UNBESTÄTIGTE HTTP-Eigenschaften** *(nicht provoziert gemäss Policy)*:
   - Exakte Payload und `Retry-After`-Header bei **`HTTP 429 Too Many Requests`**
   - Live-Verhalten bei **`HTTP 301`**, **`404`**, **`410`** (z. B. umbenannte/gelöschte Accounts)
   - Exaktes Ablehnungsverhalten ohne/mit generischem `User-Agent`

---

## 2. Vollständige Inventur aller 29 Monatsarchive (`sajanthinio`)

*(Hinweis zur Korrektur aus dem früheren Zwischenbericht: Die initiale 6-Monats-Stichprobe enthielt **578 Partien insgesamt**, bestehend aus **574 Live-Partien + 4 Daily-Partien** — nicht 578 Live-Partien. Die nachfolgenden Zahlen bilden nun die **vollständige Vollerhebung über alle 29 Archive** ab.)*

### 2.1 Gesamtzahlen & Verteilung (`N = 1'123` Partien)

- **Archive gesamt:** `29` (`2023/02` bis `2026/12`), davon **1 leeres Archiv** (`2026/06` liefert HTTP `200` mit `"games": []`).
- **Nach URL-Typ:** **`1'116` Live-Partien** (`/game/live/...`) + **`7` Daily-Partien** (`/game/daily/...`) = **`1'123` Partien**.
- **Nach `rated`:** `1'083` gewertet (`True`, entspricht exakt der Summe aus `/stats`: 537 Blitz + 332 Bullet + 210 Rapid + 4 Daily) + `40` ungewertet (`False`).
- **Nach `rules`:** `1'122` Standard-Schach (`"chess"`) + **`1` Variante (`"chess960"`)**.
- **Nach Spielmodus (`time_class`) und Zeitkontrolle (`time_control`):**

| `time_class` | Partien gesamt | Gewertet (`/stats`) | Zeitkontrollen (`time_control`: Anzahl) | V1-Analysefähig? |
|---|---:|---:|---|---|
| `blitz` | **547** | 537 | `180`: 501, `300`: 43, `300+5`: 3 | **Ja** (sofern `rules == "chess"`) |
| `bullet` | **355** | 332 | `60`: 217, `30`: 75, `20+1`: 44, `60+1`: 18, `120+1`: 1 | **Ja** (sofern `rules == "chess"`) |
| `rapid` | **214** | 210 | `600`: 213, `600+5`: 1 | **Ja** (sofern `rules == "chess"`) |
| `daily` | **7** | 4 | `1/604800`: 4, `1/259200`: 2, `1/86400`: 1 | **Nein** (V1: nur Import) |
| **Gesamt** | **1'123** | **1'083** | 12 beobachtete Zeitkontrollen | **1'115** V1-analysefähig (`1'116` Live minus `1` Chess960) |

- **Nach Jahr:** `2023`: 773 | `2024`: 66 | `2025`: 119 | `2026`: 165.
- **Reihenfolge:** In 29/29 Archiven ist das JSON-Array `games` strikt aufsteigend nach `end_time` sortiert (`archive_order_non_ascending = 0`).
- **Duplikate:** `0` doppelte `url`, `0` doppelte `uuid`, `0` doppelte PGN-SHA-256-Hashes, `0` archivübergreifende Duplikate über alle 29 Monate.

### 2.2 Vergleich `/games/{YYYY}/{MM}` (JSON `.pgn`) vs. `/games/{YYYY}/{MM}/pgn`

Geprüft an `2026/12` (140 Partien) und zuvor zusätzlich `2025/04` (66 Partien):
- **Partiemenge:** 100 % identisch (`140/140`).
- **Textinhalt:** 100 % byte-identisch je Partie nach `.strip()`.
- **Sortierung:** `/pgn` ist die **exakte Umkehrung** der JSON-Reihenfolge (neueste Partie zuerst).
- **Datenverlust bei `/pgn`:** `uuid`, `white.uuid`, `black.uuid`, `@id`, strukturierte `result`-Codes, `rated`, `accuracies`, `tcn`, `time_class`, `rules`, `initial_setup`, `start_time`, `end_time` (Unix), `tournament`.
- **Vertragliche Festlegung:** `/games/{YYYY}/{MM}` (JSON) ist die **einzige kanonische Datenquelle** für den Import.

---

## 3. Empirische Feld-Präsenzmatrix (`N = 1'123` Partien)

### 3.1 Top-Level JSON-Felder

| Feld | Anzahl | Quote | Typ | Status / Besonderheiten |
|---|---:|---:|---|---|
| `url` | 1'123 | 100.00 % | `str` | Primäre Spiel-URL; identisch zu PGN `[Link]` |
| `uuid` | 1'123 | 100.00 % | `str` (UUID) | 0 fehlend, 0 ungültig; in 2022-Doku ausgelassen, live 100 % vorhanden |
| `pgn` | 1'123 | 100.00 % | `str` | 0 fehlend, 0 leer, 0 Null-Zug-Partien (Min: 1 Ply, Max: 198 Plies) |
| `time_control` | 1'123 | 100.00 % | `str` | Identisch zu PGN `[TimeControl]` |
| `time_class` | 1'123 | 100.00 % | `str` | `bullet` / `blitz` / `rapid` / `daily` (in 2022-Doku ausgelassen) |
| `rules` | 1'123 | 100.00 % | `str` | `chess` (1'122), `chess960` (1) |
| `rated` | 1'123 | 100.00 % | `bool` | `true` (1'083), `false` (40); in 2022-Doku ausgelassen |
| `end_time` | 1'123 | 100.00 % | `int` (Unix s) | 1'123/1'123 exakt 0 s Differenz zu PGN `EndDate + EndTime` (UTC) |
| `tcn` | 1'123 | 100.00 % | `str` | Kompakte Zugkodierung (in 2022-Doku undokumentiert) |
| `initial_setup` | 1'123 | 100.00 % | `str` (FEN) | Standard-Start-FEN bei 1'122 Partien; 1× abweichend (`chess960`) |
| `fen` | 1'123 | 100.00 % | `str` (FEN) | **Schema-Drift!** 878× 4-Feld-FEN, 245× 6-Feld-FEN (s. §4.1) |
| `white`, `black` | 1'123 | 100.00 % | `object` | Alle 5 Subfelder (`@id`, `rating`, `result`, `username`, `uuid`) in 2'246/2'246 (100 %) vorhanden |
| `eco` | 1'122 | 99.91 % | `str` (URL) | **Optional!** Fehlt bei der 1 `chess960`-Partie; 18× `.../openings/Undefined` |
| `accuracies` | **179** | **15.94 %** | `{"white": float, "black": float}` | **Optional!** Nur wenn Chess.com Game Review ausgelöst wurde (s. §3.3) |
| `start_time` | **7** | **0.62 %** | `int` (Unix s) | **Nur Daily Chess** (7/7 Daily = 100 %, 0/1'116 Live = 0 %); Startzeit für Live-Partien stammt aus PGN `[UTCDate]` + `[UTCTime]`/`[StartTime]` |
| `tournament` | **2** | **0.18 %** | `str` (URL) | Optional, nur bei Turnierpartien vorhanden |
| `match` | **0** | **0.00 %** | `str` (URL) | Dokumentiert optional, im Account nicht beobachtet |

### 3.2 PGN-Header-Tags (`N = 1'123`)

- **100 % vorhanden (21 Standard-Tags):** `Event`, `Site`, `Date`, `Round`, `White`, `Black`, `Result`, `CurrentPosition`, `Timezone`, `ECO`, `ECOUrl`, `UTCDate`, `UTCTime`, `WhiteElo`, `BlackElo`, `TimeControl`, `Termination`, `StartTime`, `EndDate`, `EndTime`, `Link`.
- **Optional beobachtet:** `Tournament` (`2/1'123`), `Variant` (`1/1'123` – Chess960), `SetUp` (`1/1'123` – Chess960), `FEN` (`1/1'123` – Chess960).

### 3.3 Chess.com `accuracies`-Verteilung nach Spielmodus & Zeitraum

| Modus | Partien gesamt | Mit `accuracies` | Quote | Min (`sajanthinio`) | Median (`sajanthinio`) | Max (`sajanthinio`) |
|---|---:|---:|---:|---:|---:|---:|
| `blitz` | 547 | **107** | 19.56 % | 40.24 | 70.08 | 98.60 |
| `rapid` | 214 | **51** | 23.83 % | 26.15 | 60.75 | 91.95 |
| `bullet` | 355 | **19** | **5.35 %** | 29.77 | 67.11 | 80.25 |
| `daily` | 7 | **2** | 28.57 % | 68.68 | 74.16 | 79.63 |
| **Gesamt** | **1'123** | **179** | **15.94 %** | — | — | — |

Nach Jahr:
- `2023`: `101 / 773` (`13.07 %` — 50 Rapid, 39 Blitz, 11 Bullet, 1 Daily)
- `2024`: `5 / 66` (`7.58 %` — 4 Blitz, 1 Bullet)
- `2025`: `12 / 119` (`10.08 %` — 6 Blitz, 4 Bullet, 1 Rapid, 1 Daily)
- `2026`: `61 / 165` (`36.97 %` — 58 Blitz, 3 Bullet; davon `60 / 140` = `42.9 %` in `2026/12`)

*(Konsequenz für das Benchmark-Design in [research/BENCHMARK.md](../research/BENCHMARK.md): Eine 150-Partien-Stichprobe von 50/50/50 ist **nicht** automatisch ein 50/50/50-Accuracy-Benchmark gegen Chess.com, da in Bullet nur 19 und in Rapid nur 51 Partien überhaupt Chess.com-Accuracies besitzen!)*

---

## 4. Kritische Datenqualitäts- & Edge-Case-Befunde (Pflichtbehandlung in Phase 1)

### 4.1 Schema-Drift bei `fen` / `[CurrentPosition]` & reale Roh-FEN-Abweichungen
- `878` Partien liefern eine **4-Feld-FEN** (ohne Halbzug-/Zugzähler), `245` Partien eine **6-Feld-FEN**.
- **Exaktes Übergangsfenster bei Live-Partien:**
  - Erste Live-Partie mit 6-Feld-FEN: **`2025-03-25T22:44:53Z`** (`2025/03`: 18× 4-Feld, 5× 6-Feld).
  - Letzte Live-Partie mit 4-Feld-FEN: **`2025-04-07T21:38:34Z`** (`2025/04`: 21× 4-Feld, 45× 6-Feld).
  - Ab `2025/05`: 100 % 6-Feld-FEN; Daily-Partien waren bereits ab `2023/04` 6-Feld-FEN.
- **Im Phase-1-Vollimport entdeckte Roh-FEN-Fehler (`13/1'123` EPD-Abweichungen bei 100 % identischer Brett- und Zugrechts-Rekonstruktion):**
  - `12`× Pseudo-En-Passant-Zielfeld in Chess.com-Roh-FEN nach abschliessendem Bauern-Doppelschritt ohne legales En-Passant-Schlagrecht (vs. striktes `en_passant="legal"` = `-` in `python-chess`).
  - `1`× **illegales Rochaderecht** in Chess.com-Roh-FEN (`4k1K1/pp3p2/8/8/7r/8/8/6q1 w k -`: reklamiert `k`-Rochade ohne schwarzen Turm auf `h8`!) — durch PGN-Rekonstruktion korrekt auf `-` bereinigt.
- **Vertragliche Regel:** Reguläre Spielstellungen werden **stets aus dem PGN und der vollständigen Zughistorie rekonstruiert** (`python-chess`), niemals allein aus dem historischen `fen`-Feld! Das rohe `fen`-Feld wird unverändert archiviert und nur als Plausibilitätsabgleich (über die ersten 4 Felder / EPD) gegen die rekonstruierte Endstellung genutzt.

### 4.2 `[%clk]`-Zeitdaten: 100 % Abdeckung, aber gegensätzliche Semantik!
- **Abdeckung:** `1'123 / 1'123` Partien (100 %) und **`70'365 / 70'365` Halbzüge (100 %)** enthalten `[%clk ...]`.
- **Beobachtete Formate:** `H:MM:SS.d` (`62'584`), `H:MM:SS` (`7'780`), `HH+:MM:SS.d` (`1`, bei Daily `11:10:18.5`). Parser muss beliebige Stundenstellen (`\d+`) und optionale Nachkommastellen akzeptieren.
- **Gegensätzliche Semantik Live vs. Daily:**
  - **Live (`bullet`, `blitz`, `rapid`):** `[%clk]` ist die **verbleibende Restbedenkzeit** nach dem Zug.
  - **Daily (`daily`):** `[%clk]` ist die **verbrauchte Bedenkzeit für diesen Zug** (z. B. `0:00:00.3`, `11:10:18.5` bei `1/604800`).
  - **Regel:** `time_spent_ms` über `prev_clk - curr_clk + increment` darf ausschliesslich für Live-Partien berechnet werden (`clock_semantics = "remaining"` vs. `"elapsed_daily"`).
- **Post-Increment-Aufzeichnung:** In **67 Live-Increment-Partien** übersteigt `[%clk]` die Basiszeit (z. B. `0:00:21` nach Zug 1 in `20+1`). Der Zähler für Zug 1 muss das Increment berücksichtigen (`time_spent = max(0, base + inc - clk_1)` bzw. `prev_clk + inc - curr_clk`, mit `raw_clock_delta_ms` unbeschnitten gespeichert).

### 4.3 Gelöschte/anonymisierte Gegner & `[Termination]`-Falle
- `3` Partien enthalten anonymisierte Gegner-Handles (`x-<Ziffern>`), und in `1` Fall nennt `[Termination]` noch den alten gelöschten Benutzernamen (`"<alter_name> won by checkmate"`), während JSON/PGN bereits das anonymisierte Handle (`"x-<id>"`) führen.
- `580 / 2'246` Spielereinträge enthalten Grossbuchstaben im `username`, während `@id` stets kleingeschrieben ist (`0` Abweichungen).
- **Regel:** Spielresultat und Beendigungsgrund werden **ausschliesslich** aus `white.result`/`black.result` abgeleitet; `[Termination]` wird nur als Roh-Display-Text gespeichert. Spielervergleiche erfolgen primär über `uuid`, sekundär über `username.lower()`.

### 4.4 Beobachtete vs. dokumentierte `result`-Codes
- **11 beobachtete Codes (aus 2'246 Spielereinträgen):** `win` (1'069), `checkmated` (425), `timeout` (339), `resigned` (270), `stalemate` (38), `abandoned` (35), `timevsinsufficient` (28), `repetition` (16), `insufficient` (14), `agreed` (10), `50move` (2).
- **4 dokumentierte, bisher nicht beobachtete Codes:** `lose`, `kingofthehill`, `threecheck`, `bughousepartnerlose`.
- **Fehlertoleranz-Regel:** Unbekannte zukünftige `result`-Codes werden unverändert im Feld `white_result_raw` / `black_result_raw` gespeichert und auf `termination_normalized = "unknown"` gemappt (kein Import-Abbruch!).

### 4.5 Stabile Fallback-Identitäten & Ableitungsherkunft
- **Spiel-Identität (`source_game_key`):**
  1. Primär: `chesscom:uuid:{uuid}` (in 100 % der 1'123 Partien vorhanden)
  2. Fallback bei fehlender `uuid`: `chesscom:url:{canonical_url}` (normalisierte Spiel-URL ohne Query/Trailing-Slash)
  3. Letzter Fallback: `chesscom:hash:{sha256(end_time|white_lower|black_lower|normalized_pgn)}`
  - Die verwendete Quelle wird explizit in `identity_source` (`uuid` | `url` | `pgn_hash`) protokolliert.
- **Spieler-Identität (`player_key`):**
  1. Primär: `chesscom:uuid:{player_uuid}` (stabil auch bei Umbenennung/Anonymisierung!)
  2. Fallback: `chesscom:username:{username.lower()}`
- **Startzeit-Ableitung (`started_at_utc`):**
  - Daily: `json.start_time` (`start_time_source = "json_start_time"`)
  - Live: `PGN [UTCDate] + [UTCTime]` (`start_time_source = "pgn_utc_header"`)
  - Fallback: `NULL` (`start_time_source = "missing"`)

---

## 5. Sync-Protokoll & Rate-Limit-Vertrag

1. **Streng sequenziell:** Genau 1 laufender HTTP-Request gegen `api.chess.com`, Mindestabstand konfigurierbar (`CHESSCOM_MIN_REQUEST_INTERVAL_SECONDS = 0.2`).
2. **Pflicht-Header:** Beschreibender `User-Agent` mit Kontaktangabe, `Accept-Encoding: gzip`, `If-None-Match: <stored_etag>`.
3. **Inkrementelle Strategie & konservative Revalidierung historischer Archive:**
   - `/player/{user}` und `/player/{user}/stats` mit `If-None-Match` aktualisieren → bei `200` neuen `rating_snapshot` schreiben.
   - `/player/{user}/games/archives` mit `If-None-Match` abrufen → neu entdeckte Archive werden sofort als unvollständige `sync_state`-Einträge registriert.
   - **Keine Unveränderlichkeits-Annahme für Alt-Archive:** Da `accuracies` oder anonymisierte Gegner-Handles nachträglich erscheinen können, werden vergangene Monate konservativ per `If-None-Match` (`304` = 0 Wire-Bytes) revalidiert: aktueller Monat (und Vormonat in den ersten 7 Tagen eines neuen Monats) bei jedem Sync; letzte 3 Monate nach `24 h` (`CHESSCOM_RECENT_REVALIDATE_HOURS`); ältere Monate nach `7 Tagen` (`CHESSCOM_HISTORICAL_REVALIDATE_DAYS`).
   - **Schutz gegen 304-Maskierung:** `If-None-Match` wird nur gesendet, wenn `sync_state.import_complete == true` **und** die lokale Anzahl gespeicherter Partien + Halbzüge vollständig ist. ETags werden erst nach vollständigem atomarem Commit des Archivs gespeichert.
   - Leere Archive (`"games": []`, wie `2026/06`) werden als gültiger `import_complete = true`-Zustand gespeichert.
4. **Fehlerbehandlung & Backoff:**
   - `304 Not Modified`: Erfolg, kein Re-Parse.
   - `429` / `5xx` / Netzwerk-Timeout: Exponentieller Backoff (`5 s`, `15 s`, `45 s`, `120 s` + Jitter; respektiert `Retry-After`, sofern vorhanden).
   - `404` / `410`: Permanenter Fehler im `sync_state`, kein endloses Retry.

---

## 6. Entwurf der internen ChessLab-REST-API (ab Phase 5)

Die interne FastAPI-Schnittstelle greift ausschliesslich lesend auf persistierte Daten zu oder legt asynchrone Aufträge in `jobs` an:

| Methode & Pfad | Funktion | Phase |
|---|---|---|
| `GET /api/health` | Liveness, DB-WAL-Status, Worker-Heartbeat, Stockfish-Fingerprint | Phase 1/2 |
| `POST /api/sync/chesscom` | Stösst idempotenten Sync-Job in `jobs` an (`202 Accepted`) | Phase 1 |
| `GET /api/jobs`, `GET /api/jobs/{id}` | Job-Status, Fortschritt, Fehler, Retry-Zähler | Phase 2 |
| `GET /api/games` | Filterbare Partieliste (`time_class`, `rated`, `analysis_eligible`, Zeitraum, Eröffnung) | Phase 5 |
| `GET /api/games/{id}` | Vollständige Partie inkl. Rohmetadaten, Züge, aktiver `analysis_run`, Klassifizierungen, Taktikfehler | Phase 5 |
| `POST /api/games/{id}/analyze` | Legt idempotenten Analyse-Job (`search_profile`) an (`202 Accepted`) | Phase 2/5 |
| `GET /api/analytics/overview` | Rating-Verlauf, Accuracy-Trend, Fehlerverteilung nach Modus/Phase | Phase 5/7 |
| `GET /api/training/queue`, `POST /api/training/attempts` | Persönliche Spaced-Repetition-Aufgaben & Antwortprüfung | Phase 7 |
