"""Quality control & uncertainty logic for Layer-2 classifications (Phase 3).

Strict epistemic rules:
  - Never silently compare incompatible engine results (different engine_fingerprint_id).
  - Never invent uncalibrated numeric confidence probabilities.
  - Only emit discrete quality verdicts: `ok` | `uncertain` | `insufficient_data`
    with explicit machine-readable reasons and optional follow-up job recommendation.
"""

from __future__ import annotations

from chesslab.evaluation.models import eval_to_mover_win_pct
from chesslab.evaluation.types import (
    EvalSnapshot,
    MateTransitionResult,
    PlyContext,
    QualityAssessment,
)


def assess_ply_quality(
    ctx: PlyContext,
    *,
    raw_model_loss: float | None,
    clamped_model_loss: float | None,
    scale_type: str,
    threshold_boundaries: tuple[float, ...],
    mate_transition: MateTransitionResult,
    model_missing_reason: str | None = None,
    negative_loss_uncertain_pp: float = -5.0,
    negative_loss_uncertain_cp: float = -50.0,
    cross_profile_drift_pp: float = 10.0,
    cross_profile_drift_cp: float = 150.0,
    near_threshold_margin_pp: float = 0.5,
    near_threshold_margin_cp: float = 10.0,
) -> QualityAssessment:
    """Assess data completeness, compatibility, and evaluation stability for one ply."""
    # Executed checkmate on the board is a deterministic chess rule fact
    if mate_transition.executed_mate:
        return QualityAssessment(
            quality_status="ok",
            reasons=(),
            is_near_threshold=False,
            follow_up_recommended=False,
        )

    # Single legal move (forced) is deterministic from legal move generation
    if ctx.legal_moves_count == 1:
        return QualityAssessment(
            quality_status="ok",
            reasons=(),
            is_near_threshold=False,
            follow_up_recommended=False,
        )

    free = ctx.free_eval
    played = ctx.played_eval

    insufficient_reasons: list[str] = []
    uncertain_reasons: list[str] = []

    # 1. Missing engine data
    is_induced_draw = (
        mate_transition.transition_type == "terminal_draw"
        and mate_transition.override_category not in (None, "insufficient_data")
    )
    if free is None:
        insufficient_reasons.append("missing_free_evaluation")
    elif free.is_terminal:
        insufficient_reasons.append(f"terminal_position_before_move:{free.terminal_type or 'unknown'}")
    elif free.best_move_uci != ctx.uci and played is None and not is_induced_draw:
        insufficient_reasons.append("missing_played_restricted_evaluation")

    if model_missing_reason is not None:
        insufficient_reasons.append(model_missing_reason)

    # 2. Incompatible engine fingerprints — NEVER silently compare!
    if (
        free is not None
        and played is not None
        and free.engine_fingerprint_id != played.engine_fingerprint_id
    ):
        insufficient_reasons.append("incompatible_engine_fingerprints")

    if insufficient_reasons:
        return QualityAssessment(
            quality_status="insufficient_data",
            reasons=tuple(insufficient_reasons),
            is_near_threshold=False,
            follow_up_recommended=True,
            follow_up_reason=insufficient_reasons[0],
        )

    assert free is not None
    effective_played = played if played is not None else free

    # 3. Differing search budgets between free & restricted root search
    if (
        played is not None
        and free.requested_nodes != played.requested_nodes
    ):
        uncertain_reasons.append("mismatched_search_budgets")

    # 4. Incomplete analyses
    if free.is_incomplete or effective_played.is_incomplete:
        uncertain_reasons.append("incomplete_search")

    # 5. Time-capped results
    if free.is_time_capped or effective_played.is_time_capped:
        uncertain_reasons.append("time_capped_search")

    # 6. Bound scores (lowerbound / upperbound)
    if (
        free.is_lowerbound
        or free.is_upperbound
        or effective_played.is_lowerbound
        or effective_played.is_upperbound
    ):
        uncertain_reasons.append("bound_score")

    # 7. Contradictory root searches
    if (
        free.contradiction_detected
        or effective_played.contradiction_detected
        or mate_transition.root_contradiction
    ):
        uncertain_reasons.append("root_contradiction")

    # 8. Negative evaluation loss spike (raw value preserved unchanged)
    if raw_model_loss is not None and raw_model_loss < 0.0 and not is_induced_draw:
        neg_limit = (
            negative_loss_uncertain_cp if scale_type == "cp" else negative_loss_uncertain_pp
        )
        if raw_model_loss <= neg_limit:
            uncertain_reasons.append("negative_eval_loss_spike")

    # 9. Cross-profile instability (baseline escalation level 0 vs final escalated level)
    if ctx.baseline_free_eval is not None and ctx.baseline_free_eval.evaluation_id != free.evaluation_id:
        if _has_cross_profile_instability(
            ctx.baseline_free_eval,
            free,
            drift_pp=cross_profile_drift_pp,
            drift_cp=cross_profile_drift_cp,
        ):
            uncertain_reasons.append("cross_profile_instability")

    # 10. Near-threshold evaluation check (transparent flag; not alone a hard failure)
    is_near = False
    min_margin: float | None = None
    if clamped_model_loss is not None and threshold_boundaries:
        margin_limit = (
            near_threshold_margin_cp if scale_type == "cp" else near_threshold_margin_pp
        )
        dists = [abs(clamped_model_loss - b) for b in threshold_boundaries]
        min_margin = round(min(dists), 4)
        if min_margin <= margin_limit:
            is_near = True

    if uncertain_reasons:
        return QualityAssessment(
            quality_status="uncertain",
            reasons=tuple(dict.fromkeys(uncertain_reasons)),
            is_near_threshold=is_near,
            near_threshold_margin=min_margin,
            follow_up_recommended=True,
            follow_up_reason=uncertain_reasons[0],
        )

    return QualityAssessment(
        quality_status="ok",
        reasons=(),
        is_near_threshold=is_near,
        near_threshold_margin=min_margin,
        follow_up_recommended=False,
    )


def _has_cross_profile_instability(
    baseline: EvalSnapshot,
    deeper: EvalSnapshot,
    *,
    drift_pp: float,
    drift_cp: float,
) -> bool:
    """Detect significant evaluation drift between baseline and escalated search profiles."""
    if baseline.score_type != deeper.score_type:
        return True
    if (
        baseline.score_type == "cp"
        and baseline.mover_score_cp is not None
        and deeper.mover_score_cp is not None
    ):
        if abs(baseline.mover_score_cp - deeper.mover_score_cp) >= drift_cp:
            w1 = eval_to_mover_win_pct(baseline)
            w2 = eval_to_mover_win_pct(deeper)
            if w1 is not None and w2 is not None and abs(w1 - w2) >= drift_pp:
                return True
    return False
