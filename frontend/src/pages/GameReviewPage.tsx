import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  enqueueDeepAnalyzePly,
  enqueueGameAnalysis,
  fetchGameReview,
  type GameReviewResponse,
  type MoveReviewItem,
} from "../api/client";
import { ChessBoard } from "../components/ChessBoard";
import { EvalBar } from "../components/EvalBar";
import { EvalGraph } from "../components/EvalGraph";
import {
  buildVariationFens,
  formatClockMs,
  formatShortDate,
  formatSpentMs,
  formatWhiteEval,
  QUALITY_META,
  SPECIAL_FLAG_LABELS,
} from "../utils/chessHelpers";

export const GameReviewPage: React.FC = () => {
  const { gameId } = useParams<{ gameId: string }>();
  const numericId = Number(gameId);

  const [review, setReview] = useState<GameReviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // activePly = 0 means initial position before ply 1; activePly = k means position AFTER ply k
  const [activePly, setActivePly] = useState<number>(0);
  const [orientation, setOrientation] = useState<"white" | "black">("white");

  // Alternative engine variation sandbox (never mutates original stored game!)
  const [variationSteps, setVariationSteps] = useState<
    Array<{ uci: string; san: string; fen: string }> | null
  >(null);
  const [variationIdx, setVariationIdx] = useState<number>(0);
  const [variationLabel, setVariationLabel] = useState<string>("");

  const loadReview = useCallback(async () => {
    if (!Number.isFinite(numericId)) return;
    try {
      const res = await fetchGameReview(numericId);
      setReview(res);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Partie konnte nicht geladen werden.");
    } finally {
      setLoading(false);
    }
  }, [numericId]);

  useEffect(() => {
    setLoading(true);
    setActivePly(0);
    setVariationSteps(null);
    loadReview();
  }, [loadReview]);

  // Set default board orientation to user's color when game loads
  useEffect(() => {
    if (review) {
      setOrientation(review.game.user_side);
    }
  }, [review?.game.id]);

  // Controlled polling while analysis job is queued or running (refreshes without full reload!)
  useEffect(() => {
    if (!review) return;
    const st = review.game.analysis_status;
    if (st !== "queued" && st !== "running") return;
    const timer = window.setInterval(() => {
      loadReview();
    }, 3500);
    return () => window.clearInterval(timer);
  }, [review, loadReview]);

  const maxPly = review?.moves.length ?? 0;

  const exitVariation = useCallback(() => {
    setVariationSteps(null);
    setVariationIdx(0);
    setVariationLabel("");
  }, []);

  const jumpToPly = useCallback(
    (ply: number) => {
      exitVariation();
      setActivePly(Math.max(0, Math.min(maxPly, ply)));
    },
    [exitVariation, maxPly]
  );

  // Keyboard navigation: Left/Right/Home/End/F (flip)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (
        e.target instanceof HTMLInputElement ||
        e.target instanceof HTMLTextAreaElement ||
        e.target instanceof HTMLSelectElement
      ) {
        return;
      }
      if (e.key === "ArrowRight") {
        e.preventDefault();
        if (variationSteps) {
          setVariationIdx((i) => Math.min(variationSteps.length - 1, i + 1));
        } else {
          setActivePly((p) => Math.min(maxPly, p + 1));
        }
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        if (variationSteps) {
          if (variationIdx > 0) setVariationIdx((i) => i - 1);
          else exitVariation();
        } else {
          setActivePly((p) => Math.max(0, p - 1));
        }
      } else if (e.key === "Home") {
        e.preventDefault();
        jumpToPly(0);
      } else if (e.key === "End") {
        e.preventDefault();
        jumpToPly(maxPly);
      } else if (e.key.toLowerCase() === "f") {
        setOrientation((o) => (o === "white" ? "black" : "white"));
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [maxPly, variationSteps, variationIdx, exitVariation, jumpToPly]);

  const currentMove: MoveReviewItem | null = useMemo(() => {
    if (!review || activePly === 0) return null;
    return review.moves[activePly - 1] ?? null;
  }, [review, activePly]);

  // Display FEN, last move highlight, best move arrow, and EvalBar semantics:
  // - At ply 0: initial FEN, eval_before of ply 1 (starting position), best arrow of ply 1
  // - At ply k: fen_after of ply k, eval_after of ply k (evaluation AFTER the played move!),
  //   best arrow shows what the engine recommended BEFORE ply k if played != best
  // - In variation mode: isolated chess.js FEN (never mutates original game!)
  const displayFen = useMemo(() => {
    if (variationSteps && variationSteps[variationIdx]) {
      return variationSteps[variationIdx].fen;
    }
    if (!review) return "start";
    if (activePly === 0) return review.initial_setup_fen;
    return currentMove?.fen_after ?? review.initial_setup_fen;
  }, [review, activePly, currentMove, variationSteps, variationIdx]);

  const displayLastMoveUci = useMemo(() => {
    if (variationSteps && variationSteps[variationIdx]) {
      return variationSteps[variationIdx].uci;
    }
    return currentMove?.uci ?? null;
  }, [currentMove, variationSteps, variationIdx]);

  const displayBestArrowUci = useMemo(() => {
    if (variationSteps) return null;
    if (!review) return null;
    if (activePly === 0) return review.moves[0]?.best_move_uci ?? null;
    if (!currentMove?.best_move_uci) return null;
    return currentMove.best_move_uci !== currentMove.uci
      ? currentMove.best_move_uci
      : null;
  }, [review, activePly, currentMove, variationSteps]);

  const displayEval = useMemo(() => {
    if (!review) return null;
    if (activePly === 0) return review.moves[0]?.eval_before ?? null;
    return currentMove?.eval_after ?? null;
  }, [review, activePly, currentMove]);

  const startBestVariation = () => {
    if (!currentMove || currentMove.best_pv_uci.length === 0) return;
    const steps = buildVariationFens(currentMove.fen_before, currentMove.best_pv_uci.slice(0, 8));
    if (steps.length === 0) return;
    setVariationSteps(steps);
    setVariationIdx(0);
    setVariationLabel(`Engine-Variante ab Ply ${currentMove.ply} (statt ${currentMove.san})`);
  };

  const jumpToNextInList = (plies: number[]) => {
    if (plies.length === 0) return;
    const next = plies.find((p) => p > activePly) ?? plies[0];
    jumpToPly(next);
  };

  const handleStartAnalysis = async (profile: "quick" | "standard") => {
    if (!review) return;
    setNotice(null);
    setError(null);
    try {
      const res = await enqueueGameAnalysis(review.game.id, profile);
      setNotice(
        res.created
          ? `Analyseauftrag #${res.job_id} (${res.profile}) in die Queue eingereiht.`
          : `Analyseauftrag #${res.job_id} bereits aktiv.`
      );
      await loadReview();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Analyse konnte nicht eingereiht werden.");
    }
  };

  const handleDeepAnalyzeCurrent = async () => {
    if (!review || !currentMove) return;
    setNotice(null);
    try {
      const res = await enqueueDeepAnalyzePly(review.game.id, currentMove.ply);
      setNotice(
        `Tiefere Nachanalyse (Deep 2M, Job #${res.job_id}) für Partie #${review.game.id} (ab Ply ${currentMove.ply}) eingereiht.`
      );
      await loadReview();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Nachanalyse fehlgeschlagen.");
    }
  };

  if (loading && !review) {
    return (
      <div className="page-container">
        <div className="loading-box">Lade Game Review…</div>
      </div>
    );
  }

  if (error && !review) {
    return (
      <div className="page-container">
        <div className="error-banner">{error}</div>
        <Link to="/games" className="btn-secondary">
          ← Zurück zur Partiehistorie
        </Link>
      </div>
    );
  }

  if (!review) return null;

  const { game } = review;
  const topLabel =
    orientation === "white"
      ? `${game.black_username} (${game.black_rating ?? "?"}) · Schwarz`
      : `${game.white_username} (${game.white_rating ?? "?"}) · Weiss`;
  const bottomLabel =
    orientation === "white"
      ? `${game.white_username} (${game.white_rating ?? "?"}) · Weiss`
      : `${game.black_username} (${game.black_rating ?? "?"}) · Schwarz`;

  // Group moves into fullmove rows for clean chess notation table
  const fullmoveRows: Array<{
    num: number;
    white?: MoveReviewItem;
    black?: MoveReviewItem;
  }> = [];
  for (const mv of review.moves) {
    let row = fullmoveRows[fullmoveRows.length - 1];
    if (!row || row.num !== mv.fullmove_number) {
      row = { num: mv.fullmove_number };
      fullmoveRows.push(row);
    }
    if (mv.side_to_move === "white") row.white = mv;
    else row.black = mv;
  }

  return (
    <div className="page-container">
      <div className="page-header-row">
        <div>
          <div className="breadcrumb-row">
            <Link to="/games" className="link-accent">
              ← Partiehistorie
            </Link>
            <span className="muted-sm">· Partie #{game.id}</span>
            <span className="mode-pill-sm">{game.time_class}</span>
            <span className="muted-sm">{game.time_control_raw}</span>
            <span className="muted-sm">{formatShortDate(game.ended_at_utc)}</span>
          </div>
          <h1>
            {game.white_username} ({game.white_rating ?? "?"}) vs. {game.black_username} (
            {game.black_rating ?? "?"})
          </h1>
          <p className="muted-sm">
            {game.eco_code ? `${game.eco_code} · ` : ""}
            {game.opening_name ?? "Eröffnung unbekannt"} · Beendigung: {game.termination_normalized}
          </p>
        </div>
        <div className="controls-row">
          {game.analysis_eligible && (
            <>
              <button className="btn-primary" onClick={() => handleStartAnalysis("quick")}>
                Analysieren (V1 Quick)
              </button>
              <button className="btn-secondary" onClick={() => handleStartAnalysis("standard")}>
                Standard (500k)
              </button>
            </>
          )}
        </div>
      </div>

      {!game.analysis_eligible && (
        <div className="warning-banner" data-testid="ineligible-warning">
          <strong>Nicht unterstützt für V1-Engine-Analyse:</strong> Diese Partie hat{" "}
          <code>rules={game.rules}</code> / <code>time_class={game.time_class}</code> (
          {game.ineligible_reason ?? "ausserhalb V1-Scope"}). Du kannst die Stellung frei
          durchblättern, aber es wird keine V1-Engine-Bewertung berechnet.
        </div>
      )}

      {review.classification_meta && !review.classification_meta.is_complete_game && (
        <div className="warning-banner">
          <strong>Teilweise analysierte Partie:</strong> Abdeckung{" "}
          {review.classification_meta.coverage_pct}% (Status: {review.classification_meta.status}).
          Accuracy und Fehlerstatistiken sind unvollständig.
        </div>
      )}

      {notice && <div className="info-banner">{notice}</div>}
      {error && <div className="error-banner">{error}</div>}

      <div className="review-layout">
        {/* LEFT / CENTER: EvalBar + ChessBoard + Controls + EvalGraph */}
        <div className="review-main-col">
          {variationSteps && (
            <div className="variation-banner" data-testid="variation-banner">
              <div>
                <strong>Varianten-Modus:</strong> {variationLabel} (Schritt {variationIdx + 1}/
                {variationSteps.length}:{" "}
                <code>{variationSteps.map((s) => s.san).join(" ")}</code>)
              </div>
              <button className="btn-sm" onClick={exitVariation}>
                Zurück zur Originalpartie
              </button>
            </div>
          )}

          <div className="board-and-bar">
            <EvalBar
              evaluation={displayEval}
              orientation={orientation}
              caption={
                activePly === 0
                  ? "Ausgangsstellung (vor Ply 1)"
                  : `Nach Ply ${activePly} (${currentMove?.san ?? ""})`
              }
            />
            <ChessBoard
              fen={displayFen}
              orientation={orientation}
              lastMoveUci={displayLastMoveUci}
              bestMoveUci={displayBestArrowUci}
              topPlayerLabel={topLabel}
              bottomPlayerLabel={bottomLabel}
            />
          </div>

          <div className="nav-toolbar">
            <div className="nav-buttons">
              <button
                className="btn-secondary"
                aria-label="Erster Zug"
                onClick={() => jumpToPly(0)}
                disabled={activePly === 0 && !variationSteps}
              >
                ⏮
              </button>
              <button
                className="btn-secondary"
                aria-label="Vorheriger Zug"
                onClick={() =>
                  variationSteps
                    ? variationIdx > 0
                      ? setVariationIdx((i) => i - 1)
                      : exitVariation()
                    : jumpToPly(activePly - 1)
                }
                disabled={activePly === 0 && !variationSteps}
              >
                ◀
              </button>
              <span className="ply-indicator" data-testid="ply-indicator">
                {variationSteps
                  ? `Variante ${variationIdx + 1}/${variationSteps.length}`
                  : `Ply ${activePly} / ${maxPly}`}
              </span>
              <button
                className="btn-secondary"
                aria-label="Nächster Zug"
                onClick={() =>
                  variationSteps
                    ? setVariationIdx((i) => Math.min(variationSteps.length - 1, i + 1))
                    : jumpToPly(activePly + 1)
                }
                disabled={
                  variationSteps
                    ? variationIdx >= variationSteps.length - 1
                    : activePly >= maxPly
                }
              >
                ▶
              </button>
              <button
                className="btn-secondary"
                aria-label="Letzter Zug"
                onClick={() => jumpToPly(maxPly)}
                disabled={activePly >= maxPly && !variationSteps}
              >
                ⏭
              </button>
              <button
                className="btn-secondary"
                onClick={() => setOrientation((o) => (o === "white" ? "black" : "white"))}
              >
                Brett drehen (F)
              </button>
            </div>

            <div className="jump-buttons">
              <button
                className="btn-sm btn-danger-outline"
                disabled={review.user_blunder_plies.length === 0}
                onClick={() => jumpToNextInList(review.user_blunder_plies)}
              >
                Nächster Blunder ({review.user_blunder_plies.length})
              </button>
              <button
                className="btn-sm btn-warn-outline"
                disabled={review.user_mistake_plies.length === 0}
                onClick={() => jumpToNextInList(review.user_mistake_plies)}
              >
                Nächster Mistake ({review.user_mistake_plies.length})
              </button>
            </div>
          </div>

          <EvalGraph moves={review.moves} activePly={activePly} onSelectPly={jumpToPly} />
        </div>

        {/* RIGHT SIDEBAR: Accuracy + Move Explanation + Move List + Critical Moments */}
        <div className="review-side-col">
          {/* Accuracy Summary Card */}
          <div className="card">
            <div className="card-header-row">
              <h3>Accuracy</h3>
              <span className="muted-xs">
                {review.classification_meta
                  ? `${review.classification_meta.model_id} · Abdeckung ${review.classification_meta.coverage_pct}%`
                  : "Nicht analysiert"}
              </span>
            </div>

            {review.classification_meta ? (
              <>
                <div className="accuracy-pair">
                  <div className="acc-box">
                    <span className="muted-xs">Weiss (ChessLab exp.)</span>
                    <strong>
                      {review.primary_accuracy_white !== null
                        ? `${review.primary_accuracy_white.toFixed(1)}%`
                        : "—"}
                    </strong>
                    {review.chesscom_accuracy_reference?.white !== null &&
                      review.chesscom_accuracy_reference?.white !== undefined && (
                        <span className="muted-xs">
                          Chess.com Ref: {review.chesscom_accuracy_reference.white.toFixed(1)}%
                        </span>
                      )}
                  </div>
                  <div className="acc-box">
                    <span className="muted-xs">Schwarz (ChessLab exp.)</span>
                    <strong>
                      {review.primary_accuracy_black !== null
                        ? `${review.primary_accuracy_black.toFixed(1)}%`
                        : "—"}
                    </strong>
                    {review.chesscom_accuracy_reference?.black !== null &&
                      review.chesscom_accuracy_reference?.black !== undefined && (
                        <span className="muted-xs">
                          Chess.com Ref: {review.chesscom_accuracy_reference.black.toFixed(1)}%
                        </span>
                      )}
                  </div>
                </div>
                <p className="muted-xs" style={{ marginTop: 8 }}>
                  {review.accuracy_disclaimer}
                </p>
              </>
            ) : (
              <div className="empty-box-sm">
                Noch keine ChessLab-Analyse vorhanden.
                {review.chesscom_accuracy_reference && (
                  <div className="muted-xs" style={{ marginTop: 4 }}>
                    Externe Chess.com-Referenz: W{" "}
                    {review.chesscom_accuracy_reference.white?.toFixed(1) ?? "—"}% / S{" "}
                    {review.chesscom_accuracy_reference.black?.toFixed(1) ?? "—"}%
                  </div>
                )}
              </div>
            )}
          </div>

          {/* Selected Move Explanation Card */}
          <div className="card" data-testid="move-explanation-card">
            <div className="card-header-row">
              <h3>
                {currentMove
                  ? `${currentMove.fullmove_number}.${
                      currentMove.side_to_move === "black" ? ".." : ""
                    } ${currentMove.san}`
                  : "Startstellung"}
              </h3>
              {currentMove?.basic_quality && (
                <span
                  className={`quality-badge ${
                    QUALITY_META[currentMove.basic_quality]?.badgeClass ?? ""
                  }`}
                >
                  {QUALITY_META[currentMove.basic_quality]?.label ?? currentMove.basic_quality}
                </span>
              )}
            </div>

            {currentMove ? (
              <>
                <div className="eval-detail-grid">
                  <div>
                    <span className="muted-xs">Vor Zug (Free Root)</span>
                    <div>{formatWhiteEval(currentMove.eval_before)}</div>
                  </div>
                  <div>
                    <span className="muted-xs">Nach Zug (Played)</span>
                    <div>{formatWhiteEval(currentMove.eval_after)}</div>
                  </div>
                  <div>
                    <span className="muted-xs">Restzeit / Bedenkzeit</span>
                    <div>
                      {formatClockMs(currentMove.clock_remaining_ms)} /{" "}
                      {formatSpentMs(currentMove.time_spent_ms)}
                    </div>
                  </div>
                </div>

                {currentMove.special_flags.length > 0 && (
                  <div className="flag-chips">
                    {currentMove.special_flags.map((fl) => (
                      <span key={fl} className="flag-chip">
                        {SPECIAL_FLAG_LABELS[fl] ?? fl}
                      </span>
                    ))}
                  </div>
                )}

                <ul className="explanation-list">
                  {currentMove.explanation_items.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>

                <div className="controls-row" style={{ marginTop: 10 }}>
                  {currentMove.best_pv_uci.length > 0 && (
                    <button className="btn-sm" onClick={startBestVariation}>
                      Beste Engine-Variante abspielen ({currentMove.best_move_san ?? currentMove.best_move_uci})
                    </button>
                  )}
                  {game.analysis_eligible && (
                    <button className="btn-sm" onClick={handleDeepAnalyzeCurrent}>
                      Tiefer nachanalysieren (Deep)
                    </button>
                  )}
                </div>
              </>
            ) : (
              <p className="muted-sm">
                Nutze die Pfeiltasten (← / →) oder klicke auf einen Zug in der Zugliste.
              </p>
            )}
          </div>

          {/* Clickable Move List */}
          <div className="card move-list-card">
            <div className="card-header-row">
              <h3>Zugliste</h3>
              <span className="muted-xs">
                {review.critical_plies.length} kritische Momente
              </span>
            </div>
            <div className="move-list-scroll">
              {fullmoveRows.map((row) => (
                <div key={row.num} className="move-row">
                  <span className="move-num">{row.num}.</span>
                  {[row.white, row.black].map((mv, idx) =>
                    mv ? (
                      <button
                        key={mv.ply}
                        className={`move-cell ${activePly === mv.ply ? "move-active" : ""}`}
                        onClick={() => jumpToPly(mv.ply)}
                      >
                        <span className="move-san">{mv.san}</span>
                        {mv.basic_quality && (
                          <span
                            className={`quality-dot ${
                              QUALITY_META[mv.basic_quality]?.badgeClass ?? ""
                            }`}
                            title={QUALITY_META[mv.basic_quality]?.label ?? mv.basic_quality}
                          >
                            {QUALITY_META[mv.basic_quality]?.short ?? mv.basic_quality}
                          </span>
                        )}
                      </button>
                    ) : (
                      <span key={idx} className="move-cell-empty" />
                    )
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
