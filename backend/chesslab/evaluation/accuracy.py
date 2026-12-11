"""Game-level accuracy aggregations per player (Phase 3).

Implements four directly comparable aggregation methods separately for White & Black:
  1. `arithmetic` — unweighted arithmetic mean of included move accuracies.
  2. `harmonic` — harmonic mean with floor `max(1.0, acc)` to avoid division-by-zero collapse.
  3. `lichess_volatility` — clean-room implementation of Lichess's publicly documented
     volatility-weighted + harmonic 50/50 blend (sliding window size clamp(N//10, 2, 8),
     population stdev clamped to [0.5, 12.0]).
  4. `chesslab_experimental` — experimental 70/30 blend of volatility-weighted & harmonic means
     (strictly marked experimental pending Phase 4 empirical validation).

Enforces explicit coverage & incomplete-game guarantees:
  - A partially analyzed game is NEVER presented as complete (`is_complete_game = False`).
  - Counts of included, excluded (forced / book / uncertain / insufficient), and mate moves
    are always stored alongside accuracy.
  - Chess.com's original accuracy remains strictly separate on `games.chesscom_accuracy_*`.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from typing import Sequence

from chesslab.evaluation.types import MoveClassificationResult, PlayerAccuracySummary


@dataclass(frozen=True, slots=True)
class AccuracyPolicy:
    """Explicit, versioned inclusion/exclusion rules for game-level accuracy."""

    exclude_forced: bool = True
    exclude_book: bool = False
    exclude_uncertain: bool = True
    exclude_insufficient: bool = True
    include_mate_moves: bool = True
    min_evaluable_moves: int = 3
    harmonic_floor: float = 1.0
    volatility_weight_min: float = 0.5
    volatility_weight_max: float = 12.0

    def to_dict(self) -> dict[str, object]:
        return {
            "exclude_forced": self.exclude_forced,
            "exclude_book": self.exclude_book,
            "exclude_uncertain": self.exclude_uncertain,
            "exclude_insufficient": self.exclude_insufficient,
            "include_mate_moves": self.include_mate_moves,
            "min_evaluable_moves": self.min_evaluable_moves,
            "harmonic_floor": self.harmonic_floor,
            "volatility_weight_min": self.volatility_weight_min,
            "volatility_weight_max": self.volatility_weight_max,
        }


def compute_volatility_weights(
    white_win_pcts: Sequence[float | None],
    *,
    weight_min: float = 0.5,
    weight_max: float = 12.0,
) -> list[float]:
    """Compute Lichess-inspired sliding-window population stdev weights per ply.

    Clean-room implementation of the publicly documented Lichess algorithm:
      - Window size = clamp(len(series) // 10, 2, 8)
      - Front-padded with the initial value for early plies
      - Population standard deviation (`pstdev`) clamped to [0.5, 12.0]
    """
    n = len(white_win_pcts)
    if n == 0:
        return []
    # Fill missing values with nearest valid neighbor (or neutral 50.0) only for volatility window
    filled: list[float] = []
    last_valid = 50.0
    for val in white_win_pcts:
        if val is not None:
            last_valid = float(val)
        filled.append(last_valid)

    window_size = max(2, min(8, n // 10))
    weights: list[float] = []
    for idx in range(n):
        start = idx - window_size + 1
        if start < 0:
            window = [filled[0]] * (-start) + filled[0 : idx + 1]
        else:
            window = filled[start : idx + 1]
        stdev = statistics.pstdev(window) if len(window) >= 2 else 0.0
        weights.append(max(weight_min, min(weight_max, stdev)))
    return weights


def _arithmetic_mean(values: Sequence[float]) -> float | None:
    if not values:
        return None
    return sum(values) / float(len(values))


def _harmonic_mean(values: Sequence[float], *, floor: float = 1.0) -> float | None:
    if not values:
        return None
    denom = sum(1.0 / max(floor, v) for v in values)
    if denom <= 0.0:
        return None
    return float(len(values)) / denom


def _weighted_mean(values: Sequence[float], weights: Sequence[float]) -> float | None:
    if not values or len(values) != len(weights):
        return None
    total_w = sum(weights)
    if total_w <= 0.0:
        return _arithmetic_mean(values)
    return sum(v * w for v, w in zip(values, weights)) / total_w


def _clamp_accuracy(val: float | None) -> float | None:
    if val is None or math.isnan(val) or math.isinf(val):
        return None
    return round(max(0.0, min(100.0, val)), 4)


def aggregate_game_accuracies(
    classifications: Sequence[MoveClassificationResult],
    *,
    total_game_plies: int,
    analysis_run_complete: bool,
    policy: AccuracyPolicy | None = None,
) -> list[PlayerAccuracySummary]:
    """Compute all 4 accuracy aggregation methods for both White and Black."""
    pol = policy or AccuracyPolicy()
    ordered = sorted(classifications, key=lambda c: c.ply)

    # Full-game White Win% series for sliding-window volatility weights
    white_win_series = [c.white_win_pct_before for c in ordered]
    all_weights = compute_volatility_weights(
        white_win_series,
        weight_min=pol.volatility_weight_min,
        weight_max=pol.volatility_weight_max,
    )
    weight_by_ply = {c.ply: w for c, w in zip(ordered, all_weights)}

    # Expected total plies per side from game's total_game_plies (1-based: odd=white, even=black)
    expected_white_plies = (total_game_plies + 1) // 2 if total_game_plies > 0 else 0
    expected_black_plies = total_game_plies // 2 if total_game_plies > 0 else 0

    summaries: list[PlayerAccuracySummary] = []
    for side in ("white", "black"):
        side_rows = [c for c in ordered if c.side_to_move == side]
        expected_plies = expected_white_plies if side == "white" else expected_black_plies
        total_side_plies = max(expected_plies, len(side_rows))

        included_accs: list[float] = []
        included_weights: list[float] = []
        evaluable_count = 0
        excluded_forced = 0
        excluded_book = 0
        excluded_uncertain = 0
        excluded_insufficient = 0
        mate_plies = 0

        for row in side_rows:
            is_mate_move = (
                row.mate_transition.executed_mate
                or row.mate_transition.transition_type
                in (
                    "cp_to_positive_mate",
                    "cp_to_negative_mate",
                    "positive_mate_to_cp",
                    "negative_mate_to_cp",
                    "positive_mate_to_positive_mate",
                    "negative_mate_to_negative_mate",
                    "mate_sign_flip",
                )
            )
            if is_mate_move:
                mate_plies += 1

            if row.quality_status == "insufficient_data" or row.move_accuracy is None:
                excluded_insufficient += 1
                continue

            if row.basic_quality == "forced" or row.special_moves.only_legal_move:
                if pol.exclude_forced:
                    excluded_forced += 1
                    continue

            if row.special_moves.book_move and pol.exclude_book:
                excluded_book += 1
                continue

            if row.quality_status == "uncertain":
                if pol.exclude_uncertain:
                    excluded_uncertain += 1
                    continue

            if is_mate_move and not pol.include_mate_moves:
                continue

            evaluable_count += 1
            included_accs.append(row.move_accuracy)
            included_weights.append(weight_by_ply.get(row.ply, 1.0))

        # Coverage = analyzed/classified plies for this side divided by total player plies
        classified_ok_or_forced = len(side_rows) - excluded_insufficient
        coverage_pct = (
            round(100.0 * classified_ok_or_forced / float(total_side_plies), 2)
            if total_side_plies > 0
            else 0.0
        )
        is_complete = bool(
            analysis_run_complete
            and total_game_plies > 0
            and len(ordered) == total_game_plies
            and excluded_insufficient == 0
        )
        meets_min = len(included_accs) >= pol.min_evaluable_moves

        arith = _clamp_accuracy(_arithmetic_mean(included_accs))
        harm = _clamp_accuracy(_harmonic_mean(included_accs, floor=pol.harmonic_floor))
        vol_weighted = _weighted_mean(included_accs, included_weights)
        lichess_vol = (
            _clamp_accuracy(0.5 * (vol_weighted + harm))
            if vol_weighted is not None and harm is not None
            else None
        )
        chesslab_exp = (
            _clamp_accuracy(0.7 * vol_weighted + 0.3 * harm)
            if vol_weighted is not None and harm is not None
            else None
        )

        method_values = (
            ("arithmetic", arith),
            ("harmonic", harm),
            ("lichess_volatility", lichess_vol),
            ("chesslab_experimental", chesslab_exp),
        )
        for method_name, acc_val in method_values:
            summaries.append(
                PlayerAccuracySummary(
                    side=side,
                    aggregation_method=method_name,
                    accuracy_value=acc_val if meets_min else None,
                    total_player_plies=total_side_plies,
                    evaluable_plies=evaluable_count,
                    included_plies=len(included_accs),
                    excluded_forced_plies=excluded_forced,
                    excluded_book_plies=excluded_book,
                    excluded_uncertain_plies=excluded_uncertain,
                    excluded_insufficient_plies=excluded_insufficient,
                    mate_plies=mate_plies,
                    coverage_pct=coverage_pct,
                    is_complete_game=is_complete,
                    meets_min_moves=meets_min,
                    exclusion_policy=pol.to_dict(),
                )
            )

    return summaries
