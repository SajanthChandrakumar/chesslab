"""Versioned Phase-4 Benchmark Metrics & Game-Level Bootstrap Confidence Intervals.

Computes:
  - Full multi-class Confusion Matrix
  - Per-category Precision, Recall, F1-Score, and Macro-F1
  - Binary Blunder Precision, Recall, FPR, FNR (explicitly alongside coverage & uncertain rate!)
  - Accuracy MAE, RMSE, and systematic bias (mean(pred - ref))
  - Game-level clustered Bootstrap 95% CIs (accounting for intra-game move dependence!)
  - Breakdown by game mode, rating bucket, and game phase (opening / middlegame / endgame)
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any, Sequence

CORE_CATEGORIES: tuple[str, ...] = (
    "best",
    "excellent",
    "good",
    "inaccuracy",
    "mistake",
    "blunder",
)


@dataclass(frozen=True, slots=True)
class MoveEvalPair:
    """One paired reference vs predicted classification for metrics calculation."""

    game_id: int
    ply: int
    time_class: str
    rating_bucket: str
    phase: str  # opening | middlegame | endgame
    reference_label: str
    predicted_label: str
    predicted_quality_status: str  # ok | uncertain | insufficient_data


def game_phase_for_ply(ply: int, total_plies: int) -> str:
    """Simple, reproducible 3-phase partition for stratified reporting."""
    if ply <= 16:
        return "opening"
    if total_plies > 0 and ply >= max(24, int(total_plies * 0.7)):
        return "endgame"
    return "middlegame"


def compute_classification_metrics(
    pairs: Sequence[MoveEvalPair],
    *,
    labels: Sequence[str] = CORE_CATEGORIES,
    positive_blunder_label: str = "blunder",
) -> dict[str, Any]:
    """Compute confusion matrix, per-class P/R/F1, Macro-F1, Blunder P/R/FPR/FNR, and coverage."""
    total = len(pairs)
    uncertain_count = sum(1 for p in pairs if p.predicted_quality_status == "uncertain")
    insufficient_count = sum(1 for p in pairs if p.predicted_quality_status == "insufficient_data")
    evaluated = [
        p for p in pairs
        if p.predicted_label in labels and p.reference_label in labels
    ]
    coverage_pct = round(100.0 * len(evaluated) / float(total), 2) if total > 0 else 0.0
    uncertain_pct = round(100.0 * uncertain_count / float(total), 2) if total > 0 else 0.0

    # Confusion matrix: ref -> pred -> count
    cm: dict[str, dict[str, int]] = {
        r: {c: 0 for c in labels} for r in labels
    }
    for p in evaluated:
        cm[p.reference_label][p.predicted_label] += 1

    per_class: dict[str, dict[str, float | int | None]] = {}
    f1_vals: list[float] = []
    for lbl in labels:
        tp = cm[lbl][lbl]
        fp = sum(cm[r][lbl] for r in labels if r != lbl)
        fn = sum(cm[lbl][c] for c in labels if c != lbl)
        support = tp + fn
        prec = tp / float(tp + fp) if (tp + fp) > 0 else None
        rec = tp / float(tp + fn) if (tp + fn) > 0 else None
        f1 = (
            (2.0 * prec * rec / (prec + rec))
            if (prec is not None and rec is not None and (prec + rec) > 0)
            else (0.0 if support > 0 else None)
        )
        if f1 is not None:
            f1_vals.append(f1)
        per_class[lbl] = {
            "support": support,
            "tp": tp,
            "fp": fp,
            "fn": fn,
            "precision": round(prec, 4) if prec is not None else None,
            "recall": round(rec, 4) if rec is not None else None,
            "f1": round(f1, 4) if f1 is not None else None,
        }

    macro_f1 = round(sum(f1_vals) / float(len(f1_vals)), 4) if f1_vals else None
    exact_agree = sum(1 for p in evaluated if p.reference_label == p.predicted_label)
    agreement_pct = (
        round(100.0 * exact_agree / float(len(evaluated)), 2) if evaluated else 0.0
    )

    # Binary blunder metrics (over ALL reference-valid pairs so uncertain/excluded moves are NEVER hidden!)
    ref_valid = [p for p in pairs if p.reference_label in labels]
    b_tp = sum(
        1 for p in ref_valid
        if p.reference_label == positive_blunder_label and p.predicted_label == positive_blunder_label
    )
    b_fp = sum(
        1 for p in ref_valid
        if p.reference_label != positive_blunder_label and p.predicted_label == positive_blunder_label
    )
    b_fn = sum(
        1 for p in ref_valid
        if p.reference_label == positive_blunder_label and p.predicted_label != positive_blunder_label
    )
    b_tn = sum(
        1 for p in ref_valid
        if p.reference_label != positive_blunder_label and p.predicted_label != positive_blunder_label
    )
    b_prec = round(b_tp / float(b_tp + b_fp), 4) if (b_tp + b_fp) > 0 else None
    b_rec = round(b_tp / float(b_tp + b_fn), 4) if (b_tp + b_fn) > 0 else None
    b_fpr = round(b_fp / float(b_fp + b_tn), 4) if (b_fp + b_tn) > 0 else None
    b_fnr = round(b_fn / float(b_fn + b_tp), 4) if (b_fn + b_tp) > 0 else None

    return {
        "total_pairs": total,
        "evaluated_pairs": len(evaluated),
        "coverage_pct": coverage_pct,
        "uncertain_count": uncertain_count,
        "uncertain_pct": uncertain_pct,
        "insufficient_count": insufficient_count,
        "exact_agreement_pct": agreement_pct,
        "macro_f1": macro_f1,
        "blunder": {
            "tp": b_tp,
            "fp": b_fp,
            "fn": b_fn,
            "tn": b_tn,
            "precision": b_prec,
            "recall": b_rec,
            "fpr": b_fpr,
            "fnr": b_fnr,
        },
        "per_class": per_class,
        "confusion_matrix": cm,
    }


def bootstrap_game_level_ci(
    pairs: Sequence[MoveEvalPair],
    *,
    n_resamples: int = 1000,
    seed: int = 20261212,
) -> dict[str, dict[str, float | None]]:
    """Clustered game-level bootstrap 95% CIs for blunder precision, blunder recall, and agreement."""
    by_game: dict[int, list[MoveEvalPair]] = {}
    for p in pairs:
        by_game.setdefault(p.game_id, []).append(p)
    game_ids = sorted(by_game.keys())
    if not game_ids:
        empty = {"ci_low": None, "ci_high": None}
        return {"blunder_precision": empty, "blunder_recall": empty, "exact_agreement_pct": empty}

    rng = random.Random(seed)
    precs: list[float] = []
    recs: list[float] = []
    agrees: list[float] = []

    k = len(game_ids)
    for _ in range(n_resamples):
        sampled: list[MoveEvalPair] = []
        for _ in range(k):
            gid = game_ids[rng.randrange(k)]
            sampled.extend(by_game[gid])
        m = compute_classification_metrics(sampled)
        if m["blunder"]["precision"] is not None:
            precs.append(float(m["blunder"]["precision"]))
        if m["blunder"]["recall"] is not None:
            recs.append(float(m["blunder"]["recall"]))
        agrees.append(float(m["exact_agreement_pct"]))

    def _pct_ci(vals: list[float]) -> dict[str, float | None]:
        if not vals:
            return {"ci_low": None, "ci_high": None}
        vals.sort()
        lo = vals[int(0.025 * (len(vals) - 1))]
        hi = vals[int(0.975 * (len(vals) - 1))]
        return {"ci_low": round(lo, 4), "ci_high": round(hi, 4)}

    return {
        "blunder_precision": _pct_ci(precs),
        "blunder_recall": _pct_ci(recs),
        "exact_agreement_pct": _pct_ci(agrees),
    }


def compute_accuracy_error_metrics(
    game_side_pairs: Sequence[tuple[int, str, float, float]],
    *,
    n_bootstrap: int = 1000,
    seed: int = 20261212,
) -> dict[str, Any]:
    """Compute MAE, RMSE, systematic bias, and game-level bootstrap 95% CI on accuracy pairs.

    Each tuple is `(game_id, side, predicted_accuracy, reference_accuracy)`.
    """
    n = len(game_side_pairs)
    if n == 0:
        return {
            "count": 0,
            "games_count": 0,
            "mae": None,
            "rmse": None,
            "bias": None,
            "mae_ci95": {"ci_low": None, "ci_high": None},
        }
    diffs = [pred - ref for _, _, pred, ref in game_side_pairs]
    abs_diffs = [abs(d) for d in diffs]
    mae = sum(abs_diffs) / float(n)
    rmse = math.sqrt(sum(d * d for d in diffs) / float(n))
    bias = sum(diffs) / float(n)

    # Game-level bootstrap for MAE
    by_game: dict[int, list[float]] = {}
    for gid, _, pred, ref in game_side_pairs:
        by_game.setdefault(gid, []).append(abs(pred - ref))
    gids = sorted(by_game.keys())
    rng = random.Random(seed)
    boot_maes: list[float] = []
    for _ in range(n_bootstrap):
        sample_abs: list[float] = []
        for _ in range(len(gids)):
            sample_abs.extend(by_game[gids[rng.randrange(len(gids))]])
        if sample_abs:
            boot_maes.append(sum(sample_abs) / float(len(sample_abs)))
    boot_maes.sort()
    ci_lo = round(boot_maes[int(0.025 * (len(boot_maes) - 1))], 4) if boot_maes else None
    ci_hi = round(boot_maes[int(0.975 * (len(boot_maes) - 1))], 4) if boot_maes else None

    return {
        "count": n,
        "games_count": len(gids),
        "mae": round(mae, 4),
        "rmse": round(rmse, 4),
        "bias": round(bias, 4),
        "mae_ci95": {"ci_low": ci_lo, "ci_high": ci_hi},
    }
