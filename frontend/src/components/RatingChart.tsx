import React from "react";
import type { RatingPoint } from "../api/client";

interface RatingChartProps {
  points: RatingPoint[];
  targetElo?: number;
}

const MODE_COLORS: Record<string, string> = {
  bullet: "#d97706",
  blitz: "#0284c7",
  rapid: "#059669",
};

export const RatingChart: React.FC<RatingChartProps> = ({
  points,
  targetElo = 1000,
}) => {
  if (points.length === 0) {
    return <div className="empty-box">Keine historischen Rating-Daten im gewählten Filter.</div>;
  }

  const width = 680;
  const height = 210;
  const padL = 44;
  const padR = 16;
  const padT = 16;
  const padB = 26;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;

  const ratings = points.map((p) => p.rating);
  const minR = Math.min(350, ...ratings) - 25;
  const maxR = Math.max(targetElo + 40, ...ratings) + 25;

  const timestamps = points.map((p) => Date.parse(p.ended_at_utc) || 0);
  const minT = Math.min(...timestamps);
  const maxT = Math.max(...timestamps);
  const spanT = Math.max(1, maxT - minT);

  const xFor = (ts: number) => padL + ((ts - minT) / spanT) * plotW;
  const yFor = (r: number) => padT + ((maxR - r) / (maxR - minR)) * plotH;

  const byMode: Record<string, RatingPoint[]> = {};
  for (const pt of points) {
    (byMode[pt.time_class] ??= []).push(pt);
  }

  const yTarget = yFor(targetElo);

  return (
    <div className="rating-chart-wrap" data-testid="rating-chart">
      <svg viewBox={`0 0 ${width} ${height}`} className="rating-chart-svg">
        {/* Horizontal grid */}
        {[400, 600, 800, 1000].map((val) => {
          if (val < minR || val > maxR) return null;
          const y = yFor(val);
          return (
            <g key={val}>
              <line
                x1={padL}
                y1={y}
                x2={width - padR}
                y2={y}
                stroke={val === targetElo ? "#10b981" : "#e2e8f0"}
                strokeDasharray={val === targetElo ? "6 4" : "2 3"}
                strokeWidth={val === targetElo ? 1.6 : 1}
              />
              <text x={6} y={y + 4} fontSize="11" fill={val === targetElo ? "#047857" : "#64748b"}>
                {val}
              </text>
            </g>
          );
        })}

        <text x={width - padR - 86} y={yTarget - 5} fontSize="11" fontWeight="600" fill="#047857">
          Ziel: {targetElo} Elo
        </text>

        {Object.entries(byMode).map(([mode, pts]) => {
          const stroke = MODE_COLORS[mode] || "#334155";
          const poly = pts
            .map((p) => `${xFor(Date.parse(p.ended_at_utc) || 0).toFixed(1)},${yFor(p.rating).toFixed(1)}`)
            .join(" ");
          return (
            <polyline
              key={mode}
              fill="none"
              stroke={stroke}
              strokeWidth="2"
              points={poly}
            />
          );
        })}
      </svg>

      <div className="legend-row">
        {Object.keys(byMode).map((mode) => (
          <span key={mode} className="legend-item">
            <span className="legend-dot" style={{ background: MODE_COLORS[mode] || "#334155" }} />
            {mode.toUpperCase()} ({byMode[mode].length} Partien)
          </span>
        ))}
      </div>
    </div>
  );
};
