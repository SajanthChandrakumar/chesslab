import React from "react";
import { computeCapturedFromFen } from "../utils/chessHelpers";

interface ChessBoardProps {
  fen: string;
  orientation: "white" | "black";
  lastMoveUci?: string | null;
  bestMoveUci?: string | null;
  topPlayerLabel?: string;
  bottomPlayerLabel?: string;
}

const FILES = ["a", "b", "c", "d", "e", "f", "g", "h"];
const RANKS = ["8", "7", "6", "5", "4", "3", "2", "1"];

// Clean Unicode chess glyphs rendered with high-contrast styling (zero third-party proprietary assets)
const PIECE_GLYPHS: Record<string, string> = {
  K: "♔",
  Q: "♕",
  R: "♖",
  B: "♗",
  N: "♘",
  P: "♙",
  k: "♚",
  q: "♛",
  r: "♜",
  b: "♝",
  n: "♞",
  p: "♟",
};

function parseBoard(fen: string): Record<string, string> {
  const map: Record<string, string> = {};
  const placement = fen.split(" ")[0] || "";
  const rows = placement.split("/");
  for (let r = 0; r < 8 && r < rows.length; r++) {
    let f = 0;
    for (const ch of rows[r]) {
      if (ch >= "1" && ch <= "8") {
        f += Number(ch);
      } else {
        if (f < 8) {
          map[`${FILES[f]}${8 - r}`] = ch;
        }
        f += 1;
      }
    }
  }
  return map;
}

function squareToCoords(
  sq: string,
  orientation: "white" | "black"
): { x: number; y: number } | null {
  if (sq.length !== 2) return null;
  const fIdx = FILES.indexOf(sq[0]);
  const rIdx = RANKS.indexOf(sq[1]);
  if (fIdx < 0 || rIdx < 0) return null;
  const col = orientation === "white" ? fIdx : 7 - fIdx;
  const row = orientation === "white" ? rIdx : 7 - rIdx;
  return { x: col * 100 + 50, y: row * 100 + 50 };
}

export const ChessBoard: React.FC<ChessBoardProps> = ({
  fen,
  orientation,
  lastMoveUci,
  bestMoveUci,
  topPlayerLabel,
  bottomPlayerLabel,
}) => {
  const pieces = parseBoard(fen);
  const captured = computeCapturedFromFen(fen);
  const lastFrom = lastMoveUci && lastMoveUci.length >= 4 ? lastMoveUci.slice(0, 2) : null;
  const lastTo = lastMoveUci && lastMoveUci.length >= 4 ? lastMoveUci.slice(2, 4) : null;

  const bestFrom = bestMoveUci && bestMoveUci.length >= 4 ? bestMoveUci.slice(0, 2) : null;
  const bestTo = bestMoveUci && bestMoveUci.length >= 4 ? bestMoveUci.slice(2, 4) : null;
  const arrowStart = bestFrom ? squareToCoords(bestFrom, orientation) : null;
  const arrowEnd = bestTo ? squareToCoords(bestTo, orientation) : null;

  const displayRanks = orientation === "white" ? RANKS : [...RANKS].reverse();
  const displayFiles = orientation === "white" ? FILES : [...FILES].reverse();

  const topIsBlack = orientation === "white";
  const topCaptured = topIsBlack ? captured.capturedByBlack : captured.capturedByWhite;
  const bottomCaptured = topIsBlack ? captured.capturedByWhite : captured.capturedByBlack;
  const topDiff = topIsBlack ? -captured.materialDiffWhite : captured.materialDiffWhite;
  const bottomDiff = -topDiff;

  return (
    <div className="board-wrapper" data-testid="chess-board" data-orientation={orientation}>
      {topPlayerLabel && (
        <div className="board-player-bar">
          <span className="player-name">{topPlayerLabel}</span>
          <span className="captured-strip">
            {topCaptured.map((p, idx) => (
              <span key={idx} className="captured-piece">
                {PIECE_GLYPHS[topIsBlack ? p.toUpperCase() : p]}
              </span>
            ))}
            {topDiff > 0 && <span className="mat-diff">+{topDiff}</span>}
          </span>
        </div>
      )}

      <svg
        viewBox="0 0 800 800"
        className="chess-board-svg"
        role="img"
        aria-label={`Schachbrett (${orientation === "white" ? "Weiss unten" : "Schwarz unten"})`}
      >
        <defs>
          <marker
            id="best-arrow-head"
            markerWidth="4"
            markerHeight="4"
            refX="2.5"
            refY="2"
            orient="auto"
          >
            <polygon points="0 0, 4 2, 0 4" fill="rgba(16, 185, 129, 0.88)" />
          </marker>
        </defs>

        {displayRanks.map((rank, rIdx) =>
          displayFiles.map((file, fIdx) => {
            const sq = `${file}${rank}`;
            const isLight = (FILES.indexOf(file) + Number(rank)) % 2 === 1;
            const isLast = sq === lastFrom || sq === lastTo;
            const fill = isLast
              ? isLight
                ? "#fde68a"
                : "#d9a94e"
              : isLight
              ? "#ece7dc"
              : "#7b8fa1";
            const piece = pieces[sq];
            const isWhitePiece = piece ? piece === piece.toUpperCase() : false;

            return (
              <g key={sq} data-square={sq}>
                <rect x={fIdx * 100} y={rIdx * 100} width={100} height={100} fill={fill} />
                {fIdx === 0 && (
                  <text
                    x={fIdx * 100 + 8}
                    y={rIdx * 100 + 22}
                    fontSize="18"
                    fontWeight="600"
                    fill={isLight ? "#475569" : "#f1f5f9"}
                  >
                    {rank}
                  </text>
                )}
                {rIdx === 7 && (
                  <text
                    x={fIdx * 100 + 82}
                    y={rIdx * 100 + 92}
                    fontSize="18"
                    fontWeight="600"
                    fill={isLight ? "#475569" : "#f1f5f9"}
                  >
                    {file}
                  </text>
                )}
                {piece && (
                  <text
                    x={fIdx * 100 + 50}
                    y={rIdx * 100 + 73}
                    textAnchor="middle"
                    fontSize="74"
                    className={isWhitePiece ? "piece-white" : "piece-black"}
                  >
                    {PIECE_GLYPHS[piece] || piece}
                  </text>
                )}
              </g>
            );
          })
        )}

        {arrowStart && arrowEnd && (
          <line
            x1={arrowStart.x}
            y1={arrowStart.y}
            x2={arrowEnd.x}
            y2={arrowEnd.y}
            stroke="rgba(16, 185, 129, 0.85)"
            strokeWidth="14"
            strokeLinecap="round"
            markerEnd="url(#best-arrow-head)"
            data-testid="best-move-arrow"
          />
        )}
      </svg>

      {bottomPlayerLabel && (
        <div className="board-player-bar">
          <span className="player-name">{bottomPlayerLabel}</span>
          <span className="captured-strip">
            {bottomCaptured.map((p, idx) => (
              <span key={idx} className="captured-piece">
                {PIECE_GLYPHS[topIsBlack ? p : p.toUpperCase()]}
              </span>
            ))}
            {bottomDiff > 0 && <span className="mat-diff">+{bottomDiff}</span>}
          </span>
        </div>
      )}
    </div>
  );
};
