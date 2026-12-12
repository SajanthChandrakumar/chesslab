import { Chess } from "chess.js";
import type { EvalPointSchema } from "../api/client";

/**
 * Format a White-POV evaluation for display.
 * Missing engine data ALWAYS returns "n/a" (never falsely shown as "0.00").
 */
export function formatWhiteEval(ev: EvalPointSchema | null | undefined): string {
  if (!ev || !ev.score_type || ev.score_type === "none") {
    return "n/a";
  }
  if (ev.score_type === "terminal_mate") {
    return ev.white_win_pct === 100 ? "1-0 #" : "0-1 #";
  }
  if (ev.score_type === "terminal_draw") {
    return "0.00";
  }
  if (ev.score_type === "mate" && ev.white_mate !== null) {
    if (ev.white_mate > 0) return `M${ev.white_mate}`;
    if (ev.white_mate < 0) return `-M${Math.abs(ev.white_mate)}`;
    return "#";
  }
  if (ev.score_type === "cp" && ev.white_cp !== null) {
    const pawns = ev.white_cp / 100;
    return `${pawns >= 0 ? "+" : ""}${pawns.toFixed(2)}`;
  }
  return "n/a";
}

/**
 * Compute White's visual bar percentage in [4, 96] for CP (capped at +-800 cp)
 * or 100 / 0 for forced mate. Returns null when engine data is missing.
 */
export function evalToWhiteBarPercent(
  ev: EvalPointSchema | null | undefined
): number | null {
  if (!ev || !ev.score_type || ev.score_type === "none") {
    return null;
  }
  if (ev.score_type === "terminal_mate") {
    return ev.white_win_pct === 100 ? 100 : 0;
  }
  if (ev.score_type === "terminal_draw") {
    return 50;
  }
  if (ev.score_type === "mate" && ev.white_mate !== null) {
    return ev.white_mate > 0 ? 100 : 0;
  }
  if (ev.score_type === "cp" && ev.white_cp !== null) {
    const capped = Math.max(-800, Math.min(800, ev.white_cp));
    // Smooth capped visual mapping (NOT human win probability!)
    const pct = 50 + (capped / 800) * 45;
    return Math.max(5, Math.min(95, pct));
  }
  return null;
}

/**
 * Format remaining clock ms as mm:ss (or ss.d when < 10s). Never displays 0:00 for null!
 */
export function formatClockMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || ms < 0) return "—";
  const totalSec = ms / 1000;
  if (totalSec < 10) {
    return `${totalSec.toFixed(1)}s`;
  }
  const mins = Math.floor(totalSec / 60);
  const secs = Math.floor(totalSec % 60);
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function formatSpentMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || ms < 0) return "—";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  return iso.slice(0, 10);
}

export interface CapturedSummary {
  capturedByWhite: string[]; // black pieces missing from board
  capturedByBlack: string[]; // white pieces missing from board
  materialDiffWhite: number;
}

const START_COUNTS: Record<string, number> = { p: 8, n: 2, b: 2, r: 2, q: 1 };
const PIECE_VALS: Record<string, number> = { p: 1, n: 3, b: 3, r: 5, q: 9 };
const PIECE_ORDER = ["q", "r", "b", "n", "p"];

export function computeCapturedFromFen(fen: string): CapturedSummary {
  const whitePresent: Record<string, number> = { p: 0, n: 0, b: 0, r: 0, q: 0 };
  const blackPresent: Record<string, number> = { p: 0, n: 0, b: 0, r: 0, q: 0 };

  const placement = fen.split(" ")[0] || "";
  for (const ch of placement) {
    const low = ch.toLowerCase();
    if (!(low in START_COUNTS)) continue;
    if (ch === ch.toUpperCase()) {
      whitePresent[low] += 1;
    } else {
      blackPresent[low] += 1;
    }
  }

  const capturedByWhite: string[] = [];
  const capturedByBlack: string[] = [];
  let wMat = 0;
  let bMat = 0;

  for (const pt of PIECE_ORDER) {
    wMat += whitePresent[pt] * PIECE_VALS[pt];
    bMat += blackPresent[pt] * PIECE_VALS[pt];
    const blackMissing = Math.max(0, START_COUNTS[pt] - blackPresent[pt]);
    const whiteMissing = Math.max(0, START_COUNTS[pt] - whitePresent[pt]);
    for (let i = 0; i < blackMissing; i++) capturedByWhite.push(pt);
    for (let i = 0; i < whiteMissing; i++) capturedByBlack.push(pt);
  }

  return {
    capturedByWhite,
    capturedByBlack,
    materialDiffWhite: wMat - bMat,
  };
}

/**
 * Play a sequence of UCI moves on an isolated `chess.js` instance starting from `startFen`.
 * Never mutates the original stored game.
 */
export function buildVariationFens(
  startFen: string,
  pvUci: string[]
): Array<{ uci: string; san: string; fen: string }> {
  const chess = new Chess(startFen);
  const steps: Array<{ uci: string; san: string; fen: string }> = [];
  for (const uci of pvUci) {
    if (uci.length < 4) break;
    const from = uci.slice(0, 2);
    const to = uci.slice(2, 4);
    const promotion = uci.length > 4 ? uci[4] : undefined;
    try {
      const mv = chess.move({ from, to, promotion });
      if (!mv) break;
      steps.push({ uci, san: mv.san, fen: chess.fen() });
    } catch {
      break;
    }
  }
  return steps;
}

export const QUALITY_META: Record<
  string,
  { label: string; badgeClass: string; short: string }
> = {
  best: { label: "Best", badgeClass: "q-best", short: "Best" },
  excellent: { label: "Excellent", badgeClass: "q-excellent", short: "Exc" },
  good: { label: "Good", badgeClass: "q-good", short: "Good" },
  inaccuracy: { label: "Inaccuracy", badgeClass: "q-inaccuracy", short: "Inacc" },
  mistake: { label: "Mistake", badgeClass: "q-mistake", short: "Mist" },
  blunder: { label: "Blunder", badgeClass: "q-blunder", short: "Blund" },
  forced: { label: "Forced", badgeClass: "q-forced", short: "Forced" },
  uncertain: { label: "Uncertain", badgeClass: "q-uncertain", short: "Unc" },
  insufficient_data: {
    label: "Insufficient Data",
    badgeClass: "q-insufficient",
    short: "n/a",
  },
};

export const SPECIAL_FLAG_LABELS: Record<string, string> = {
  brilliant_candidate: "Brilliant (Kandidat)",
  great_candidate: "Great (Kandidat)",
  sacrifice: "Figurenopfer",
  only_good_move: "Einziger guter Zug",
  only_legal_move: "Erzwungen",
  missed_win: "Verpasste Chance",
  missed_mate: "Verpasstes Matt",
  allows_mate: "Matt zugelassen",
  book_move: "Buchzug",
  uncertain: "Unsicher",
};
