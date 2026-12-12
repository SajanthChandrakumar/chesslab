import React from "react";
import type { EvalPointSchema } from "../api/client";
import { evalToWhiteBarPercent, formatWhiteEval } from "../utils/chessHelpers";

interface EvalBarProps {
  evaluation: EvalPointSchema | null | undefined;
  orientation: "white" | "black";
  caption: string;
}

export const EvalBar: React.FC<EvalBarProps> = ({
  evaluation,
  orientation,
  caption,
}) => {
  const whitePct = evalToWhiteBarPercent(evaluation);
  const label = formatWhiteEval(evaluation);
  const hasData = whitePct !== null;
  const whiteHeight = hasData ? whitePct : 50;

  // When White is at bottom, White fills from bottom; when Black is at bottom, White fills from top.
  const whiteAtBottom = orientation === "white";

  return (
    <div
      className="eval-bar-container"
      title={`${caption} — Engine-Bewertung (Weiss-POV, keine menschliche Gewinnwahrscheinlichkeit)`}
      data-testid="eval-bar"
    >
      <div className={`eval-bar-track ${hasData ? "" : "eval-bar-missing"}`}>
        {hasData ? (
          <div
            className="eval-bar-white"
            style={{
              height: `${whiteHeight}%`,
              bottom: whiteAtBottom ? 0 : "auto",
              top: whiteAtBottom ? "auto" : 0,
            }}
          />
        ) : (
          <div className="eval-bar-na">n/a</div>
        )}
      </div>
      <div className="eval-bar-label" data-testid="eval-bar-label">
        {label}
      </div>
    </div>
  );
};
