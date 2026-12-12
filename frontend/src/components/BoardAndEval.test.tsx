import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ChessBoard } from "./ChessBoard";
import { EvalBar } from "./EvalBar";

describe("ChessBoard and EvalBar components", () => {
  it("renders board orientation and best-move arrow", () => {
    render(
      <ChessBoard
        fen="rnbqkbnr/pppppppp/8/8/4P3/8/PPPP1PPP/RNBQKBNR b KQkq - 0 1"
        orientation="black"
        lastMoveUci="e2e4"
        bestMoveUci="c7c5"
      />
    );
    const board = screen.getByTestId("chess-board");
    expect(board.getAttribute("data-orientation")).toBe("black");
    expect(screen.getByTestId("best-move-arrow")).toBeTruthy();
  });

  it("renders EvalBar with n/a for missing data and M2 for forced mate", () => {
    const { rerender } = render(
      <EvalBar evaluation={null} orientation="white" caption="Test" />
    );
    expect(screen.getByTestId("eval-bar-label").textContent).toBe("n/a");

    rerender(
      <EvalBar
        evaluation={{
          score_type: "mate",
          white_cp: null,
          white_mate: 2,
          mover_cp: null,
          mover_mate: 2,
          white_win_pct: 100,
          is_lowerbound: false,
          is_upperbound: false,
          depth: 18,
          nodes: 100000,
          search_profile: "quick",
          is_time_capped: false,
          is_incomplete: false,
        }}
        orientation="white"
        caption="Mate"
      />
    );
    expect(screen.getByTestId("eval-bar-label").textContent).toBe("M2");
  });
});
