import React, { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  fetchJobs,
  retryAllFailedJobs,
  retryJob,
  type JobsListResponse,
} from "../api/client";

export const JobsPage: React.FC = () => {
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [data, setData] = useState<JobsListResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadJobs = async () => {
    try {
      const res = await fetchJobs(statusFilter);
      setData(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Jobs konnten nicht geladen werden.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    setLoading(true);
    loadJobs();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusFilter]);

  // Controlled polling: 3s while jobs are active, 15s when idle
  useEffect(() => {
    const active =
      (data?.counts_by_status.queued ?? 0) + (data?.counts_by_status.running ?? 0) > 0;
    const intervalMs = active ? 3000 : 15000;
    const id = window.setInterval(loadJobs, intervalMs);
    return () => window.clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, statusFilter]);

  const handleRetryOne = async (jobId: number) => {
    setNotice(null);
    try {
      await retryJob(jobId);
      setNotice(`Job #${jobId} erneut in die Warteschlange gestellt.`);
      await loadJobs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry fehlgeschlagen.");
    }
  };

  const handleRetryAll = async () => {
    setNotice(null);
    try {
      const res = await retryAllFailedJobs();
      setNotice(`${res.requeued} fehlgeschlagene Jobs erneut eingereiht.`);
      await loadJobs();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Retry fehlgeschlagen.");
    }
  };

  return (
    <div className="page-container">
      <div className="page-header-row">
        <div>
          <h1>Analyseverwaltung (SQLite Job Queue)</h1>
          <p className="muted-sm">
            Persistente Warteschlange für Stockfish-Worker · Kontrolliertes Polling ohne Seitenreload
          </p>
        </div>
        <div className="controls-row">
          <select
            aria-label="Job-Status-Filter"
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="all">Alle Status</option>
            <option value="queued">Wartend (queued)</option>
            <option value="running">Laufend (running)</option>
            <option value="completed">Abgeschlossen (completed)</option>
            <option value="failed">Fehlgeschlagen (failed)</option>
          </select>
          <button
            className="btn-secondary"
            disabled={(data?.counts_by_status.failed ?? 0) === 0}
            onClick={handleRetryAll}
          >
            Alle Fehler wiederholen
          </button>
          <button className="btn-secondary" onClick={loadJobs}>
            Aktualisieren
          </button>
        </div>
      </div>

      {notice && <div className="info-banner">{notice}</div>}
      {error && <div className="error-banner">{error}</div>}

      {data && (
        <section className="cards-grid-4">
          {(["queued", "running", "completed", "failed"] as const).map((st) => (
            <div key={st} className="card stat-card">
              <div className="stat-label">{st.toUpperCase()}</div>
              <div className="stat-val">{data.counts_by_status[st] ?? 0}</div>
            </div>
          ))}
        </section>
      )}

      <div className="card">
        {loading && !data ? (
          <div className="loading-box">Lade Analyse-Jobs…</div>
        ) : data && data.items.length === 0 ? (
          <div className="empty-box">Keine Jobs in diesem Filter.</div>
        ) : (
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Job</th>
                  <th>Partie</th>
                  <th>Profil</th>
                  <th>Status</th>
                  <th>Fortschritt</th>
                  <th>Versuche</th>
                  <th>Fehler</th>
                  <th>Aktion</th>
                </tr>
              </thead>
              <tbody>
                {data?.items.map((j) => {
                  const pct =
                    j.progress_total > 0
                      ? Math.round((j.progress_done / j.progress_total) * 100)
                      : j.status === "completed"
                      ? 100
                      : 0;
                  return (
                    <tr key={j.id}>
                      <td>#{j.id}</td>
                      <td>
                        {j.game_id ? (
                          <Link to={`/games/${j.game_id}`} className="link-accent">
                            Partie #{j.game_id}
                          </Link>
                        ) : (
                          "—"
                        )}
                      </td>
                      <td>{j.profile_name ?? "—"}</td>
                      <td>
                        <span className={`status-pill status-${j.status}`}>{j.status}</span>
                      </td>
                      <td>
                        <div className="mini-progress">
                          <div className="mini-progress-fill" style={{ width: `${pct}%` }} />
                        </div>
                        <span className="muted-xs">
                          {j.progress_done}/{j.progress_total} ({pct}%)
                        </span>
                      </td>
                      <td>
                        {j.attempt_count}/{j.max_attempts}
                      </td>
                      <td className="muted-xs">{j.last_error ?? "—"}</td>
                      <td>
                        {j.status === "failed" && (
                          <button className="btn-sm" onClick={() => handleRetryOne(j.id)}>
                            Retry
                          </button>
                        )}
                        {j.status === "completed" && j.game_id && (
                          <Link to={`/games/${j.game_id}`} className="btn-link">
                            Ansehen
                          </Link>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
