import React from "react";
import type { MoveReviewItem } from "../api/client";
import { evalToWhiteBarPercent, formatWhiteEval } from "../utils/chessHelpers";

interface EvalGraphProps {
  moves: MoveReviewItem[];
  activePly: number;
  onSelectPly: (ply: number) => void;
}

/**
 * Interactive SVG evaluation graph over the game.
 * - Uses `eval_after` for each ply (evaluation AFTER the played move).
 * - Missing engine evaluations render as explicit gaps (never falsely plotted as 0.00).
 * - Click on any point jumps directly to that ply.
 */
export const EvalGraph: React.FC<EvalGraphProps> = ({
  moves,
  activePly,
  onSelectPly,
}) => {
  if (moves.length === 0) {
    return <div className="empty-box">Keine Züge für Evaluationsgraph vorhanden.</div>;
  }

  const width = 640;
  const height = 140;
  const padX = 16;
  const padY = 14;
  const plotW = width - padX * 2;
  const plotH = height - padY * 2;

  const xForIndex = (idx: number) =>
    moves.length === 1
      ? padX + plotW / 2
      : padX + (idx / (moves.length - 1)) * plotW;

  const yForPct = (whitePct: number) => padY + ((100 - whitePct) / 100) * plotH;

  // Build disconnected polyline segments so missing evaluations remain visible gaps!
  const segments: Array<Array<{ x: number; y: number; ply: number }>> = [];
  let current: Array<{ x: number; y: number; ply: number }> = [];

  moves.forEach((mv, idx) => {
    const pct = evalToWhiteBarPercent(mv.eval_after);
    if (pct === null) {
      if (current.length > 0) {
        segments.push(current);
        current = [];
      }
    } else {
      current.push({ x: xForIndex(idx), y: yForPct(pct), ply: mv.ply });
    }
  });
  if (current.length > 0) segments.push(current);

  const hasAnyEval = segments.length > 0;

  return (
    <div className="eval-graph-card" data-testid="eval-graph">
      <div className="card-header-row">
        <span className="card-title">Evaluationsverlauf (nach jedem Zug, Weiss-POV)</span>
        <span className="muted-sm">Klick auf Punkt springt zum Zug</span>
      </div>

      {!hasAnyEval ? (
        <div className="empty-box">
          Noch keine Engine-Bewertungen gespeichert (fehlende Daten werden nicht als 0.00 dargestellt).
        </div>
      ) : (
        <svg viewBox={`0 0 ${width} ${height}`} className="eval-graph-svg">
          {/* 0.00 center line */}
          <line
            x1={padX}
            y1={yForPct(50)}
            x2={width - padX}
            y2={yForPct(50)}
            stroke="#cbd5e1"
            strokeDasharray="4 4"
            strokeWidth="1"
          />

          {segments.map((seg, sIdx) => (
            <polyline
              key={sIdx}
              fill="none"
              stroke="#0f766e"
              strokeWidth="2.2"
              points={seg.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ")}
            />
          ))}

          {moves.map((mv, idx) => {
            const pct = evalToWhiteBarPercent(mv.eval_after);
            if (pct === null) return null;
            const x = xForIndex(idx);
            const y = yForPct(pct);
            const isSelected = mv.ply === activePly;
            const isBlunder = mv.basic_quality === "blunder";
            const isMistake = mv.basic_quality === "mistake";
            const fill = isSelected
              ? "#0f172a"
              : isBlunder
              ? "#dc2626"
              : isMistake
              ? "#d97706"
              : "#0f766e";
            const r = isSelected ? 5.5 : isBlunder || isMistake ? 4 : 2.6;

            return (
              <circle
                key={mv.ply}
                cx={x}
                cy={y}
                r={r}
                fill={fill}
                stroke={isSelected ? "#ffffff" : "none"}
                strokeWidth={isSelected ? 1.5 : 0}
                style={{ cursor: "pointer" }}
                onClick={() => onSelectPly(mv.ply)}
              >
                <title>
                  {`Ply ${mv.ply} (${mv.san}): ${formatWhiteEval(mv.eval_after)} [${mv.basic_quality ?? "n/a"}]`}
                </title>
              </circle>
            );
          })}
        </svg>
      )}
    </div>
  );
};
