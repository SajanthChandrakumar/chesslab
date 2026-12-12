import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  fetchOverview,
  fetchRatings,
  triggerSync,
  type OverviewResponse,
  type RatingHistoryResponse,
} from "../api/client";
import { RatingChart } from "../components/RatingChart";
import { formatShortDate } from "../utils/chessHelpers";

export const OverviewPage: React.FC = () => {
  const [modeFilter, setModeFilter] = useState<string>("all");
  const [daysFilter, setDaysFilter] = useState<string>("all");
  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [ratings, setRatings] = useState<RatingHistoryResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState<boolean>(false);
  const [syncMsg, setSyncMsg] = useState<string | null>(null);

  const loadData = async () => {
    setLoading(true);
    setError(null);
    try {
      const params = {
        time_class: modeFilter === "all" ? undefined : modeFilter,
        days: daysFilter === "all" ? undefined : Number(daysFilter),
      };
      const [ov, rat] = await Promise.all([
        fetchOverview(params),
        fetchRatings(params),
      ]);
      setOverview(ov);
      setRatings(rat);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Fehler beim Laden.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [modeFilter, daysFilter]);

  const handleSync = async () => {
    setSyncing(true);
    setSyncMsg(null);
    try {
      const res = await triggerSync("incremental");
      if (res.status === "error") {
        setSyncMsg(`Sync-Fehler: ${res.error ?? "unbekannt"}`);
      } else {
        setSyncMsg(`Sync abgeschlossen (${res.status}).`);
        await loadData();
      }
    } catch (err) {
      setSyncMsg(err instanceof Error ? err.message : "Sync fehlgeschlagen.");
    } finally {
      setSyncing(false);
    }
  };

  return (
    <div className="page-container">
      <div className="page-header-row">
        <div>
          <h1>Overview — {overview?.username ?? "sajanthinio"}</h1>
          <p className="muted-sm">
            Ziel: 1000 Elo in Bullet, Blitz und Rapid · Aktuelle Rating-Snapshots und historische Partieratings strikt getrennt
          </p>
        </div>
        <div className="controls-row">
          <select
            aria-label="Spielmodus-Filter"
            value={modeFilter}
            onChange={(e) => setModeFilter(e.target.value)}
          >
            <option value="all">Alle Modi</option>
            <option value="bullet">Bullet</option>
            <option value="blitz">Blitz</option>
            <option value="rapid">Rapid</option>
          </select>
          <select
            aria-label="Zeitraum-Filter"
            value={daysFilter}
            onChange={(e) => setDaysFilter(e.target.value)}
          >
            <option value="all">Gesamter Zeitraum</option>
            <option value="30">Letzte 30 Tage</option>
            <option value="90">Letzte 90 Tage</option>
            <option value="365">Letzte 12 Monate</option>
          </select>
          <button
            className="btn-primary"
            onClick={handleSync}
            disabled={syncing}
          >
            {syncing ? "Synchronisiere…" : "Chess.com Sync"}
          </button>
        </div>
      </div>

      {syncMsg && <div className="info-banner">{syncMsg}</div>}
      {error && <div className="error-banner">{error}</div>}
      {loading && !overview && <div className="loading-box">Lade Dashboard-Daten…</div>}

      {overview && (
        <>
          <section className="cards-grid-3">
            {overview.modes.map((card) => (
              <div key={card.time_class} className="card mode-card">
                <div className="card-header-row">
                  <span className="mode-pill">{card.time_class.toUpperCase()}</span>
                  <span className="muted-sm">
                    Best: {card.best_rating ?? "—"}
                  </span>
                </div>
                <div className="rating-big">
                  {card.current_rating ?? "—"}
                  <span className="rating-target"> / {card.target_elo}</span>
                </div>
                <div className="progress-track">
                  <div
                    className="progress-fill"
                    style={{ width: `${card.progress_pct ?? 0}%` }}
                  />
                </div>
                <div className="meta-lines">
                  <span>
                    Abstand zu 1000:{" "}
                    <strong>
                      {card.distance_to_target !== null
                        ? card.distance_to_target > 0
                          ? `-${card.distance_to_target} Elo`
                          : "Ziel erreicht"
                        : "—"}
                    </strong>
                  </span>
                  <span className="muted-sm">
                    Snapshot: {formatShortDate(card.snapshot_captured_at_utc)} · Letzte Partie:{" "}
                    {card.latest_game_rating ?? "—"} ({formatShortDate(card.latest_game_ended_at_utc)})
                  </span>
                  <span className="muted-sm">
                    {card.games_played} Partien ({card.wins}S / {card.losses}N / {card.draws}R) ·{" "}
                    {card.analyzed_games} analysiert
                  </span>
                </div>
              </div>
            ))}
          </section>

          <section className="cards-grid-4">
            <div className="card stat-card">
              <div className="stat-label">Gespielte Partien (V1)</div>
              <div className="stat-val">{overview.totals.games_played}</div>
              <div className="muted-sm">
                {overview.totals.wins}S · {overview.totals.losses}N · {overview.totals.draws}R
              </div>
            </div>
            <div className="card stat-card">
              <div className="stat-label">Analysierte Partien</div>
              <div className="stat-val">{overview.totals.analyzed_games}</div>
              <div className="muted-sm">
                Abdeckung: {overview.totals.analysis_coverage_pct}%
              </div>
            </div>
            <div className="card stat-card">
              <div className="stat-label">Analyse-Queue</div>
              <div className="stat-val">
                {(overview.active_jobs.queued ?? 0) + (overview.active_jobs.running ?? 0)} aktiv
              </div>
              <div className="muted-sm">
                {overview.active_jobs.completed ?? 0} fertig · {overview.active_jobs.failed ?? 0} Fehler
              </div>
            </div>
            <div className="card stat-card">
              <div className="stat-label">Letzter Sync</div>
              <div className="stat-val-sm">
                {overview.last_successful_sync_utc
                  ? overview.last_successful_sync_utc.replace("T", " ").slice(0, 16)
                  : "—"}
              </div>
              <div className="muted-sm">UTC · sequenziell via Public API</div>
            </div>
          </section>

          <section className="card">
            <div className="card-header-row">
              <h2>Historischer Rating-Verlauf (aus Partiehistorie)</h2>
              <span className="muted-sm">
                {ratings?.points.length ?? 0} gewertete/abgeschlossene Punkte
              </span>
            </div>
            <RatingChart points={ratings?.points ?? []} targetElo={1000} />
          </section>

          <section className="card">
            <div className="card-header-row">
              <h2>Neueste Partien</h2>
              <Link to="/games" className="link-accent">
                Alle Partien anzeigen →
              </Link>
            </div>
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Datum</th>
                    <th>Modus</th>
                    <th>Gegner</th>
                    <th>Farbe</th>
                    <th>Ergebnis</th>
                    <th>ChessLab Acc.</th>
                    <th>Status</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {overview.recent_games.map((g) => (
                    <tr key={g.id}>
                      <td>{formatShortDate(g.ended_at_utc)}</td>
                      <td>
                        <span className="mode-pill-sm">{g.time_class}</span>
                      </td>
                      <td>
                        {g.opponent_username}{" "}
                        <span className="muted-sm">({g.opponent_rating ?? "?"})</span>
                      </td>
                      <td>{g.user_side === "white" ? "Weiss" : "Schwarz"}</td>
                      <td>
                        <span className={`outcome-badge outcome-${g.outcome_for_user}`}>
                          {g.outcome_for_user === "win"
                            ? "Sieg"
                            : g.outcome_for_user === "loss"
                            ? "Niederlage"
                            : "Remis"}
                        </span>
                      </td>
                      <td>
                        {g.chesslab_accuracy_user !== null
                          ? `${g.chesslab_accuracy_user.toFixed(1)}%`
                          : "—"}
                      </td>
                      <td>
                        <span className={`status-pill status-${g.analysis_status}`}>
                          {g.analysis_status}
                        </span>
                      </td>
                      <td>
                        <Link to={`/games/${g.id}`} className="btn-link">
                          Review
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
};
