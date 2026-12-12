import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  enqueueBulkAnalysis,
  enqueueGameAnalysis,
  fetchGames,
  type PaginatedGamesResponse,
} from "../api/client";
import { formatShortDate } from "../utils/chessHelpers";

export const GamesPage: React.FC = () => {
  const [page, setPage] = useState(1);
  const [timeClass, setTimeClass] = useState("all");
  const [outcome, setOutcome] = useState("all");
  const [side, setSide] = useState("all");
  const [rated, setRated] = useState("all");
  const [analyzed, setAnalyzed] = useState("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [opponent, setOpponent] = useState("");
  const [profile, setProfile] = useState<"quick" | "standard">("quick");

  const [data, setData] = useState<PaginatedGamesResponse | null>(null);
  const [selectedIds, setSelectedIds] = useState<number[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadGames = async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchGames({
        page,
        page_size: 20,
        time_class: timeClass,
        outcome,
        side,
        rated,
        analyzed,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        opponent: opponent.trim() || undefined,
      });
      setData(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Fehler beim Laden der Partien.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadGames();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, timeClass, outcome, side, rated, analyzed, dateFrom, dateTo]);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setPage(1);
    loadGames();
  };

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id)
        ? prev.filter((x) => x !== id)
        : prev.length < 20
        ? [...prev, id]
        : prev
    );
  };

  const handleAnalyzeSingle = async (gameId: number) => {
    setNotice(null);
    setError(null);
    try {
      const res = await enqueueGameAnalysis(gameId, profile);
      setNotice(
        res.created
          ? `Analyseauftrag #${res.job_id} für Partie #${gameId} (${res.profile}) eingereiht.`
          : `Analyseauftrag #${res.job_id} für Partie #${gameId} besteht bereits (idempotent).`
      );
      await loadGames();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Analyse konnte nicht gestartet werden.");
    }
  };

  const handleAnalyzeBulk = async () => {
    if (selectedIds.length === 0) return;
    setNotice(null);
    setError(null);
    try {
      const res = await enqueueBulkAnalysis(selectedIds, profile);
      setNotice(
        `Bulk-Analyse (${profile}): ${res.created} neu eingereiht, ${res.reused_existing} bereits aktiv, ${res.skipped_ineligible.length} übersprungen.`
      );
      setSelectedIds([]);
      await loadGames();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Bulk-Analyse fehlgeschlagen.");
    }
  };

  return (
    <div className="page-container">
      <div className="page-header-row">
        <div>
          <h1>Partiehistorie</h1>
          <p className="muted-sm">
            Serverseitig gefiltert &amp; paginiert · {data ? `${data.total} Treffer` : "…"}
          </p>
        </div>
        <div className="controls-row">
          <select
            aria-label="Analyseprofil"
            value={profile}
            onChange={(e) => setProfile(e.target.value as "quick" | "standard")}
          >
            <option value="quick">Profil: Quick (100k V1)</option>
            <option value="standard">Profil: Standard (500k)</option>
          </select>
          <button
            className="btn-primary"
            disabled={selectedIds.length === 0}
            onClick={handleAnalyzeBulk}
          >
            Auswahl analysieren ({selectedIds.length}/20)
          </button>
        </div>
      </div>

      <form className="card filter-grid" onSubmit={handleSearchSubmit}>
        <select aria-label="Modus" value={timeClass} onChange={(e) => { setTimeClass(e.target.value); setPage(1); }}>
          <option value="all">Modus: Alle</option>
          <option value="bullet">Bullet</option>
          <option value="blitz">Blitz</option>
          <option value="rapid">Rapid</option>
          <option value="daily">Daily (nur Ansicht)</option>
        </select>

        <select aria-label="Ergebnis" value={outcome} onChange={(e) => { setOutcome(e.target.value); setPage(1); }}>
          <option value="all">Ergebnis: Alle</option>
          <option value="win">Sieg</option>
          <option value="loss">Niederlage</option>
          <option value="draw">Remis</option>
        </select>

        <select aria-label="Farbe" value={side} onChange={(e) => { setSide(e.target.value); setPage(1); }}>
          <option value="all">Farbe: Beide</option>
          <option value="white">Weiss</option>
          <option value="black">Schwarz</option>
        </select>

        <select aria-label="Gewertet" value={rated} onChange={(e) => { setRated(e.target.value); setPage(1); }}>
          <option value="all">Wertung: Alle</option>
          <option value="true">Gewertet</option>
          <option value="false">Ungewertet</option>
        </select>

        <select aria-label="Analysestatus" value={analyzed} onChange={(e) => { setAnalyzed(e.target.value); setPage(1); }}>
          <option value="all">Analyse: Alle</option>
          <option value="true">Analysiert</option>
          <option value="false">Nicht analysiert</option>
        </select>

        <input
          type="date"
          aria-label="Von Datum"
          value={dateFrom}
          onChange={(e) => { setDateFrom(e.target.value); setPage(1); }}
        />
        <input
          type="date"
          aria-label="Bis Datum"
          value={dateTo}
          onChange={(e) => { setDateTo(e.target.value); setPage(1); }}
        />

        <div className="search-inline">
          <input
            type="text"
            placeholder="Gegnername…"
            value={opponent}
            onChange={(e) => setOpponent(e.target.value)}
          />
          <button type="submit" className="btn-secondary">
            Suchen
          </button>
        </div>
      </form>

      {notice && <div className="info-banner">{notice}</div>}
      {error && <div className="error-banner">{error}</div>}

      <div className="card">
        {loading && !data ? (
          <div className="loading-box">Lade Partien…</div>
        ) : data && data.items.length === 0 ? (
          <div className="empty-box">Keine Partien entsprechen den gewählten Filtern.</div>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th></th>
                  <th>Datum</th>
                  <th>Modus</th>
                  <th>Gegner (Elo)</th>
                  <th>Farbe / Elo</th>
                  <th>Ergebnis</th>
                  <th>Eröffnung</th>
                  <th>ChessLab Acc.</th>
                  <th>Chess.com Ref</th>
                  <th>Status</th>
                  <th>Aktion</th>
                </tr>
              </thead>
              <tbody>
                {data?.items.map((g) => (
                  <tr key={g.id}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Partie ${g.id} auswählen`}
                        disabled={!g.analysis_eligible}
                        checked={selectedIds.includes(g.id)}
                        onChange={() => toggleSelect(g.id)}
                      />
                    </td>
                    <td>{formatShortDate(g.ended_at_utc)}</td>
                    <td>
                      <span className="mode-pill-sm">{g.time_class}</span>
                      <div className="muted-xs">{g.time_control_raw}</div>
                    </td>
                    <td>
                      <strong>{g.opponent_username}</strong>{" "}
                      <span className="muted-sm">({g.opponent_rating ?? "?"})</span>
                    </td>
                    <td>
                      {g.user_side === "white" ? "Weiss" : "Schwarz"} ({g.user_rating ?? "?"})
                    </td>
                    <td>
                      <span className={`outcome-badge outcome-${g.outcome_for_user}`}>
                        {g.outcome_for_user === "win"
                          ? "Sieg"
                          : g.outcome_for_user === "loss"
                          ? "Niederlage"
                          : "Remis"}
                      </span>
                      <div className="muted-xs">{g.termination_normalized}</div>
                    </td>
                    <td className="opening-cell">
                      {g.eco_code ? `${g.eco_code} ` : ""}
                      {g.opening_name ?? "—"}
                    </td>
                    <td>
                      {g.chesslab_accuracy_user !== null
                        ? `${g.chesslab_accuracy_user.toFixed(1)}%`
                        : "—"}
                    </td>
                    <td>
                      {g.chesscom_accuracy_user !== null
                        ? `${g.chesscom_accuracy_user.toFixed(1)}%`
                        : "—"}
                    </td>
                    <td>
                      <span className={`status-pill status-${g.analysis_status}`}>
                        {g.analysis_status}
                      </span>
                    </td>
                    <td className="actions-cell">
                      <Link to={`/games/${g.id}`} className="btn-link">
                        Review
                      </Link>
                      {g.analysis_eligible && g.analysis_status !== "analyzed" && (
                        <button
                          className="btn-sm"
                          onClick={() => handleAnalyzeSingle(g.id)}
                        >
                          Analysieren
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {data && data.total_pages > 1 && (
          <div className="pagination-row">
            <button
              className="btn-secondary"
              disabled={page <= 1}
              onClick={() => setPage((p) => Math.max(1, p - 1))}
            >
              ← Zurück
            </button>
            <span className="muted-sm">
              Seite {data.page} von {data.total_pages} ({data.total} Partien)
            </span>
            <button
              className="btn-secondary"
              disabled={page >= data.total_pages}
              onClick={() => setPage((p) => Math.min(data.total_pages, p + 1))}
            >
              Weiter →
            </button>
          </div>
        )}
      </div>
    </div>
  );
};
