import { describe, expect, it } from "vitest";
import {
  buildVariationFens,
  computeCapturedFromFen,
  evalToWhiteBarPercent,
  formatClockMs,
  formatWhiteEval,
} from "./chessHelpers";

describe("chessHelpers", () => {
  it("formats CP, Mate, and missing evaluations without falsely showing 0.00", () => {
    expect(formatWhiteEval(null)).toBe("n/a");
    expect(formatWhiteEval(undefined)).toBe("n/a");
    expect(
      formatWhiteEval({
        score_type: "cp",
        white_cp: 145,
        white_mate: null,
        mover_cp: 145,
        mover_mate: null,
        white_win_pct: 63,
        is_lowerbound: false,
        is_upperbound: false,
        depth: 16,
        nodes: 100000,
        search_profile: "quick",
        is_time_capped: false,
        is_incomplete: false,
      })
    ).toBe("+1.45");
    expect(
      formatWhiteEval({
        score_type: "mate",
        white_cp: null,
        white_mate: 3,
        mover_cp: null,
        mover_mate: 3,
        white_win_pct: 100,
        is_lowerbound: false,
        is_upperbound: false,
        depth: 18,
        nodes: 100000,
        search_profile: "quick",
        is_time_capped: false,
        is_incomplete: false,
      })
    ).toBe("M3");
    expect(
      formatWhiteEval({
        score_type: "mate",
        white_cp: null,
        white_mate: -2,
        mover_cp: null,
        mover_mate: -2,
        white_win_pct: 0,
        is_lowerbound: false,
        is_upperbound: false,
        depth: 18,
        nodes: 100000,
        search_profile: "quick",
        is_time_capped: false,
        is_incomplete: false,
      })
    ).toBe("-M2");
  });

  it("caps visual bar percent for extreme CP values and returns null for missing eval", () => {
    expect(evalToWhiteBarPercent(null)).toBeNull();
    const extreme = evalToWhiteBarPercent({
      score_type: "cp",
      white_cp: 2500,
      white_mate: null,
      mover_cp: 2500,
      mover_mate: null,
      white_win_pct: 99,
      is_lowerbound: false,
      is_upperbound: false,
      depth: 20,
      nodes: 100000,
      search_profile: "quick",
      is_time_capped: false,
      is_incomplete: false,
    });
    expect(extreme).toBe(95);
  });

  it("replays alternative engine variations including castling and promotion safely", () => {
    // Castling
    const castleFen = "r3k2r/pppppppp/8/8/8/8/PPPPPPPP/R3K2R w KQkq - 0 1";
    const steps = buildVariationFens(castleFen, ["e1g1", "e8c8"]);
    expect(steps).toHaveLength(2);
    expect(steps[0].san).toBe("O-O");
    expect(steps[1].san).toBe("O-O-O");

    // Promotion
    const promoFen = "4k3/P7/8/8/8/8/8/4K3 w - - 0 1";
    const promoSteps = buildVariationFens(promoFen, ["a7a8q"]);
    expect(promoSteps).toHaveLength(1);
    expect(promoSteps[0].san).toBe("a8=Q+");
  });

  it("computes captured pieces and clock formatting accurately", () => {
    const cap = computeCapturedFromFen(
      "rnbqkbnr/pppp1ppp/8/4p3/4P3/8/PPPP1PPP/RNBQKBNR w KQkq - 0 2"
    );
    expect(cap.capturedByWhite).toHaveLength(0);
    expect(cap.materialDiffWhite).toBe(0);

    expect(formatClockMs(null)).toBe("—");
    expect(formatClockMs(185000)).toBe("3:05");
    expect(formatClockMs(4200)).toBe("4.2s");
  });
});
